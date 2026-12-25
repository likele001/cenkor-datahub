<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { RouterLink } from 'vue-router'

import { ApiFailure } from '@/api/http'
import { listConnectors, listSources, type ConnectorInfo, type SourceItem } from '@/api/sources'
import DhButton from '@/components/ui/DhButton.vue'
import DhCode from '@/components/ui/DhCode.vue'
import DhEmpty from '@/components/ui/DhEmpty.vue'
import DhInput from '@/components/ui/DhInput.vue'
import DhPagination from '@/components/ui/DhPagination.vue'
import DhSkeleton from '@/components/ui/DhSkeleton.vue'
import DhStatusBadge from '@/components/ui/DhStatusBadge.vue'
import DhTable from '@/components/ui/DhTable.vue'

const items = ref<SourceItem[]>([])
const connectors = ref<ConnectorInfo[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = 20
const keyword = ref('')
const loading = ref(false)
const loaded = ref(false)
const errorMessage = ref('')

const filtered = computed(() => {
  const text = keyword.value.trim().toLowerCase()
  if (!text) return items.value
  return items.value.filter(
    (item) =>
      item.key.toLowerCase().includes(text) ||
      item.name.toLowerCase().includes(text) ||
      item.source_type.toLowerCase().includes(text)
  )
})

const hasFilter = computed(() => keyword.value.trim().length > 0)

async function load(): Promise<void> {
  loading.value = true
  errorMessage.value = ''
  try {
    const result = await listSources({ page: page.value, page_size: pageSize })
    items.value = result.items
    total.value = result.total
  } catch (error) {
    errorMessage.value = error instanceof ApiFailure ? error.message : '加载数据源失败'
  } finally {
    loading.value = false
    loaded.value = true
  }
}

async function loadConnectors(): Promise<void> {
  try {
    connectors.value = (await listConnectors()).items
  } catch {
    connectors.value = []
  }
}

async function onPage(next: number): Promise<void> {
  if (next === page.value) return
  page.value = next
  await load()
}

onMounted(async () => {
  await Promise.all([load(), loadConnectors()])
})
</script>

<template>
  <section class="page">
    <div class="page-head">
      <div>
        <h1>数据源</h1>
        <p>已登记的数据源与同步入口；点击 Key 进入详情查看同步任务与实时 CDC。</p>
      </div>
    </div>

    <div class="card">
      <div class="card-head">
        <h2>数据源列表</h2>
        <div class="card-actions">
          <div class="dh-list-search">
            <DhInput
              v-model="keyword"
              type="search"
              icon="search"
              clearable
              placeholder="搜索 key / 名称 / 类型"
              aria-label="搜索数据源"
            />
          </div>
          <DhButton icon="refresh" :loading="loading" @click="load">刷新</DhButton>
        </div>
      </div>

      <div v-if="errorMessage" class="dh-empty-wrap">
        <DhEmpty title="数据源加载失败" :description="errorMessage">
          <DhButton icon="refresh" @click="load">重试</DhButton>
        </DhEmpty>
      </div>

      <DhSkeleton v-else-if="loading && !loaded" variant="table" :rows="8" :delay="0" />

      <template v-else>
        <DhTable v-if="filtered.length" label="数据源列表">
          <table class="table dh-table-wide">
            <thead>
              <tr>
                <th scope="col">Key</th>
                <th scope="col">名称</th>
                <th scope="col">类型</th>
                <th scope="col">业务域</th>
                <th scope="col">状态</th>
                <th scope="col" class="num">同步任务</th>
                <th scope="col">更新时间</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="item in filtered" :key="item.key">
                <td>
                  <RouterLink :to="`/source/${item.key}`" class="dh-source-link">
                    <DhCode>{{ item.key }}</DhCode>
                  </RouterLink>
                </td>
                <td>{{ item.name }}</td>
                <td><span class="badge">{{ item.source_type }}</span></td>
                <td>{{ item.biz_domain }}</td>
                <td>
                  <DhStatusBadge :tone="item.status === 'active' ? 'ok' : 'neutral'" dot>
                    {{ item.status }}
                  </DhStatusBadge>
                </td>
                <td class="num">{{ item.job_count }}</td>
                <td class="muted">{{ item.updated_at ?? '—' }}</td>
              </tr>
            </tbody>
          </table>
        </DhTable>

        <DhEmpty
          v-else-if="hasFilter"
          title="没有匹配的数据源"
          :description="`当前页没有与“${keyword.trim()}”匹配的结果，可清空搜索或切换页码。`"
        />
        <DhEmpty v-else title="暂无数据源" description="尚未登记任何数据源。" />
      </template>

      <DhPagination
        v-if="total > 0"
        :page="page"
        :page-size="pageSize"
        :total="total"
        label="数据源分页"
        @update:page="onPage"
      />
    </div>

    <div class="card">
      <div class="card-head">
        <h2>可用连接器</h2>
      </div>
      <div v-if="connectors.length" class="chip-list">
        <span v-for="conn in connectors" :key="conn.type_key" class="chip">
          <DhCode>{{ conn.type_key }}</DhCode>
          <small>{{ conn.supported_modes.join(' / ') }}</small>
        </span>
      </div>
      <p v-else class="muted small dh-connectors-empty">未获取到连接器列表</p>
    </div>
  </section>
</template>

<style scoped>
.dh-list-search {
  width: 240px;
  max-width: 100%;
}

.dh-empty-wrap {
  padding: var(--dh-space-4) 0;
}

.dh-source-link {
  display: inline-flex;
  align-items: center;
  border-radius: var(--dh-radius-xs);
  text-decoration: none;
}

.dh-source-link:hover .dh-code {
  color: var(--dh-color-link-hover);
  text-decoration: underline;
  text-underline-offset: 2px;
}

.dh-connectors-empty {
  margin: 0;
}

@media (max-width: 640px) {
  .dh-list-search {
    width: 100%;
  }
}
</style>
