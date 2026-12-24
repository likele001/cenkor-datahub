<script setup lang="ts">
import { onMounted, ref } from 'vue'

import { ApiFailure } from '@/api/http'
import { listRoles, listUsers, type RoleItem, type UserItem } from '@/api/users'

const users = ref<UserItem[]>([])
const roles = ref<RoleItem[]>([])
const errorMessage = ref('')
const loading = ref(true)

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
  }
}

onMounted(load)
</script>

<template>
  <section class="page">
    <p v-if="errorMessage" class="card empty">{{ errorMessage }}</p>
    <template v-else>
      <div class="card">
        <div class="card-head">
          <h2>用户</h2>
          <button class="btn ghost" type="button" @click="load">刷新</button>
        </div>
        <table class="table">
          <thead>
            <tr>
              <th>用户名</th>
              <th>显示名</th>
              <th>角色</th>
              <th>状态</th>
              <th>超管</th>
              <th>最近登录</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="item in users" :key="item.id">
              <td>{{ item.username }}</td>
              <td>{{ item.display_name || '—' }}</td>
              <td>
                <span v-for="role in item.roles" :key="role" class="badge">{{ role }}</span>
              </td>
              <td>{{ item.status }}</td>
              <td>{{ item.is_superuser ? '是' : '否' }}</td>
              <td class="muted">{{ item.last_login_at ?? '—' }}</td>
            </tr>
            <tr v-if="loading">
              <td colspan="6" class="empty">加载中…</td>
            </tr>
          </tbody>
        </table>
      </div>

      <div class="card">
        <div class="card-head"><h2>角色与权限点</h2></div>
        <table class="table">
          <thead>
            <tr>
              <th>角色</th>
              <th>名称</th>
              <th>内置</th>
              <th class="num">权限点数</th>
              <th>权限码</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="role in roles" :key="role.code">
              <td>{{ role.code }}</td>
              <td>{{ role.name }}</td>
              <td>{{ role.is_builtin ? '是' : '否' }}</td>
              <td class="num">{{ role.permissions.length }}</td>
              <td class="muted wrap">{{ role.permissions.join(', ') || '—' }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </template>
  </section>
</template>
