<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import { ApiFailure } from '@/api/http'
import { listRoles, listUsers, type RoleItem, type UserItem } from '@/api/users'
import DhButton from '@/components/ui/DhButton.vue'
import DhCode from '@/components/ui/DhCode.vue'
import DhEmpty from '@/components/ui/DhEmpty.vue'
import DhSkeleton from '@/components/ui/DhSkeleton.vue'
import DhStatusBadge from '@/components/ui/DhStatusBadge.vue'
import DhTable from '@/components/ui/DhTable.vue'

const users = ref<UserItem[]>([])
const roles = ref<RoleItem[]>([])
const errorMessage = ref('')
const loading = ref(true)
const loaded = ref(false)

const userCount = computed(() => users.value.length)

async function load(): Promise<void> {
  loading.value = true
  errorMessage.value = ''
  try {
    const [userResult, roleResult] = await Promise.all([listUsers(1, 50), listRoles()])
    users.value = userResult.items
    roles.value = roleResult.items
  } catch (error) {
    errorMessage.value = error instanceof ApiFailure ? error.message : '加载失败'
  } finally {
    loading.value = false
    loaded.value = true
  }
}

onMounted(load)
</script>

<template>
  <section class="page">
    <div class="page-head">
      <div>
        <h1>用户与角色</h1>
        <p>账号、内置角色与权限点总览；用户增删改由后端账号治理接口维护。</p>
      </div>
    </div>

    <div v-if="errorMessage && !loaded" class="card">
      <DhEmpty title="加载失败" :description="errorMessage">
        <DhButton icon="refresh" @click="load">重试</DhButton>
      </DhEmpty>
    </div>

    <template v-else>
      <div v-if="errorMessage" class="dh-banner dh-banner--danger" role="alert">
        <div class="dh-banner__body">{{ errorMessage }}</div>
        <div class="dh-banner__actions">
          <DhButton size="sm" @click="load">重试</DhButton>
        </div>
      </div>

      <div class="card">
        <div class="card-head">
          <h2>用户</h2>
          <div class="card-actions">
            <span class="muted small">共 {{ userCount }} 个账号</span>
            <DhButton icon="refresh" :loading="loading" @click="load">刷新</DhButton>
          </div>
        </div>

        <DhSkeleton v-if="loading && !loaded" variant="table" :rows="5" :delay="0" />

        <DhTable v-else-if="users.length" label="用户列表">
          <table class="table dh-table-wide">
            <thead>
              <tr>
                <th scope="col">用户名</th>
                <th scope="col">显示名</th>
                <th scope="col">角色</th>
                <th scope="col">状态</th>
                <th scope="col">超管</th>
                <th scope="col">最近登录</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="item in users" :key="item.id">
                <td><DhCode>{{ item.username }}</DhCode></td>
                <td>{{ item.display_name || '—' }}</td>
                <td>
                  <span class="dh-role-list">
                    <span v-for="role in item.roles" :key="role" class="badge">{{ role }}</span>
                    <span v-if="!item.roles.length" class="muted">—</span>
                  </span>
                </td>
                <td>
                  <DhStatusBadge :tone="item.status === 'active' ? 'ok' : 'neutral'" dot>
                    {{ item.status }}
                  </DhStatusBadge>
                </td>
                <td>
                  <DhStatusBadge :tone="item.is_superuser ? 'info' : 'neutral'" dot>
                    {{ item.is_superuser ? '是' : '否' }}
                  </DhStatusBadge>
                </td>
                <td class="muted">{{ item.last_login_at ?? '—' }}</td>
              </tr>
            </tbody>
          </table>
        </DhTable>

        <DhEmpty v-else title="暂无用户" description="尚未创建任何账号。" />
      </div>

      <div class="card">
        <div class="card-head">
          <h2>角色与权限点</h2>
        </div>

        <DhSkeleton v-if="loading && !loaded" variant="table" :rows="4" :delay="0" />

        <DhTable v-else-if="roles.length" label="角色与权限点列表">
          <table class="table dh-table-wide">
            <thead>
              <tr>
                <th scope="col">角色</th>
                <th scope="col">名称</th>
                <th scope="col">内置</th>
                <th scope="col" class="num">权限点数</th>
                <th scope="col">权限码</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="role in roles" :key="role.code">
                <td><DhCode>{{ role.code }}</DhCode></td>
                <td>
                  {{ role.name }}
                  <span v-if="role.description" class="muted small dh-role-desc">{{ role.description }}</span>
                </td>
                <td>
                  <DhStatusBadge :tone="role.is_builtin ? 'info' : 'neutral'" dot>
                    {{ role.is_builtin ? '内置' : '自定义' }}
                  </DhStatusBadge>
                </td>
                <td class="num">{{ role.permissions.length }}</td>
                <td class="muted small wrap">{{ role.permissions.join(', ') || '—' }}</td>
              </tr>
            </tbody>
          </table>
        </DhTable>

        <DhEmpty v-else title="暂无角色" description="后端未返回任何角色定义。" />
      </div>
    </template>
  </section>
</template>

<style scoped>
.dh-role-list {
  display: inline-flex;
  flex-wrap: wrap;
  gap: 4px;
}

.dh-role-desc {
  display: block;
  margin-top: 2px;
}
</style>
