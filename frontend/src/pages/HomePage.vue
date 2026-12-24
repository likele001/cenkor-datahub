<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import { fetchDeep, type DeepData } from '@/api/health'
import { ApiFailure } from '@/api/http'
import { queryMetric, type MetricQueryResult } from '@/api/metrics'
import { listSources, type SourceItem } from '@/api/sources'
import { useUserStore } from '@/stores/user'

const user = useUserStore()

const deep = ref<DeepData | null>(null)
const deepStatus = ref(0)
const loading = ref(true)
const metric = ref<MetricQueryResult | null>(null)
const metricError = ref('')
const sources = ref<SourceItem[]>([])
const sourceTotal = ref(0)

const okCount = computed(
  () => Object.values(deep.value?.checks ?? {}).filter((item) => item.ok).length
)
const totalChecks = computed(() => Object.keys(deep.value?.checks ?? {}).length)
const totalOutput = computed(() => {
  const rows = metric.value?.rows ?? []
  return rows.reduce((sum, row) => sum + Number(row.output_qty ?? 0), 0)
})

async function loadDeep(): Promise<void> {
  loading.value = true
  try {
    const result = await fetchDeep()
    deepStatus.value = result.status
    deep.value = result.body.data
  } finally {
    loading.value = false
  }
}

async function loadMetric(): Promise<void> {
  metricError.value = ''
  try {
    metric.value = await queryMetric('output_qty', { dimensions: ['date'], limit: 7 })
  } catch (error) {
    metricError.value = error instanceof ApiFailure ? error.message : '指标查询失败'
  }
}

async function loadSources(): Promise<void> {
  if (!user.has('datahub:source:read')) return
  try {
    const result = await listSources({ page: 1, page_size: 5 })
    sources.value = result.items
    sourceTotal.value = result.total
  } catch {
    // 数据源区块失败不影响自检展示
  }
}

onMounted(async () => {
  await Promise.all([loadDeep(), loadMetric(), loadSources()])
})
</script>

<template>
  <section class="page">
    <div class="stat-grid">
      <article class="stat-card">
        <span class="stat-label">部署自检</span>
        <strong class="stat-value">{{ okCount }} / {{ totalChecks }}</strong>
        <span class="stat-foot" :class="deep?.all_ok ? 'text-ok' : 'text-warn'">
          {{ deep?.all_ok ? '全部通过' : `HTTP ${deepStatus}` }}
        </span>
      </article>
      <article class="stat-card">
        <span class="stat-label">API 版本</span>
        <strong class="stat-value">{{ deep?.version ?? '—' }}</strong>
        <span class="stat-foot muted">VERSION 文件为唯一来源</span>
      </article>
      <article class="stat-card">
        <span class="stat-label">近 7 日产量</span>
        <strong class="stat-value">{{ metricError ? '—' : totalOutput.toLocaleString() }}</strong>
        <span class="stat-foot muted">{{ metricError || `行数 ${metric?.row_count ?? 0}` }}</span>
      </article>
      <article class="stat-card">
        <span class="stat-label">数据源</span>
        <strong class="stat-value">{{ sourceTotal }}</strong>
        <span class="stat-foot muted">已登记（未删除）</span>
      </article>
    </div>

    <div class="card">
      <div class="card-head">
        <h2>部署自检明细</h2>
        <button class="btn ghost" type="button" @click="loadDeep">刷新</button>
      </div>
      <div v-if="loading" class="empty">加载中…</div>
      <div v-else class="check-grid">
        <div
          v-for="(item, key) in deep?.checks ?? {}"
          :key="key"
          class="check-item"
          :class="item.ok ? 'ok' : 'fail'"
        >
          <span class="check-key">{{ key }}</span>
          <span class="check-detail">{{ item.detail }}</span>
        </div>
      </div>
    </div>

    <div class="card">
      <div class="card-head">
        <h2>产量趋势（output_qty · 近 7 日）</h2>
      </div>
      <p v-if="metricError" class="empty">{{ metricError }}</p>
      <table v-else class="table">
        <thead>
          <tr>
            <th>日期</th>
            <th class="num">产量</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in metric?.rows ?? []" :key="String(row.date)">
            <td>{{ row.date }}</td>
            <td class="num">{{ Number(row.output_qty ?? 0).toLocaleString() }}</td>
          </tr>
          <tr v-if="!metric?.rows?.length">
            <td colspan="2" class="empty">暂无数据</td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>
