<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { RouterLink } from 'vue-router'

import { ApiFailure } from '@/api/http'
import { listConnectors, listSources, type ConnectorInfo, type SourceItem } from '@/api/sources'

const items = ref<SourceItem[]>([])
const connectors = ref<ConnectorInfo[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = 20
const keyword = ref('')
const loading = ref(false)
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
  }
}

async function loadConnectors(): Promise<void> {
  try {
    connectors.value = (await listConnectors()).items
  } catch {
    connectors.value = []
  }
}

function changePage(delta: number): void {
  const next = page.value + delta
  const maxPage = Math.max(1, Math.ceil(total.value / pageSize))
  if (next < 1 || next > maxPage) return
  page.value = next
  void load()
}

onMounted(async () => {
  await Promise.all([load(), loadConnectors()])
})
</script>

<template>
  <section class="page">
    <div class="card">
      <div class="card-head">
        <h2>数据源</h2>
        <div class="card-actions">
          <input v-model="keyword" class="input" type="search" placeholder="搜索 key / 名称 / 类型" />
          <button class="btn ghost" type="button" @click="load">刷新</button>
        </div>
      </div>

      <p v-if="errorMessage" class="empty">{{ errorMessage }}</p>
      <table v-else class="table">
        <thead>
          <tr>
            <th>Key</th>
            <th>名称</th>
            <th>类型</th>
            <th>业务域</th>
            <th>状态</th>
            <th class="num">同步任务</th>
            <th>更新时间</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="item in filtered" :key="item.key">
            <td>
              <RouterLink :to="`/source/${item.key}`" class="link">{{ item.key }}</RouterLink>
            </td>
            <td>{{ item.name }}</td>
            <td><span class="badge">{{ item.source_type }}</span></td>
            <td>{{ item.biz_domain }}</td>
            <td>
              <span class="dot" :class="item.status === 'active' ? 'dot-ok' : 'dot-off'" />
              {{ item.status }}
            </td>
            <td class="num">{{ item.job_count }}</td>
            <td class="muted">{{ item.updated_at ?? '—' }}</td>
          </tr>
          <tr v-if="!loading && !filtered.length">
            <td colspan="7" class="empty">暂无数据源</td>
          </tr>
          <tr v-if="loading">
            <td colspan="7" class="empty">加载中…</td>
          </tr>
        </tbody>
      </table>

      <div class="pager">
        <span class="muted">共 {{ total }} 条 · 第 {{ page }} 页</span>
        <div class="card-actions">
          <button class="btn ghost" type="button" :disabled="page <= 1" @click="changePage(-1)">
            上一页
          </button>
          <button
            class="btn ghost"
            type="button"
            :disabled="page * pageSize >= total"
            @click="changePage(1)"
          >
            下一页
          </button>
        </div>
      </div>
    </div>

    <div class="card">
      <div class="card-head"><h2>可用连接器</h2></div>
      <div class="chip-list">
        <span v-for="conn in connectors" :key="conn.type_key" class="chip">
          {{ conn.type_key }}
          <small>{{ conn.supported_modes.join(' / ') }}</small>
        </span>
        <span v-if="!connectors.length" class="empty">未获取到连接器列表</span>
      </div>
    </div>
  </section>
</template>
