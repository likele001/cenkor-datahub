<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import { fetchDeep, type DeepData } from '@/api/health'
import { ApiFailure } from '@/api/http'
import { queryMetric, type MetricQueryResult } from '@/api/metrics'
import { listSources, type SourceItem } from '@/api/sources'
import DhButton from '@/components/ui/DhButton.vue'
import DhCode from '@/components/ui/DhCode.vue'
import DhEmpty from '@/components/ui/DhEmpty.vue'
import DhIcon from '@/components/ui/DhIcon.vue'
import DhKpiCard from '@/components/ui/DhKpiCard.vue'
import DhSkeleton from '@/components/ui/DhSkeleton.vue'
import DhSparkline from '@/components/ui/DhSparkline.vue'
import DhTable from '@/components/ui/DhTable.vue'
import { useUserStore } from '@/stores/user'

const user = useUserStore()

const deep = ref<DeepData | null>(null)
const deepStatus = ref(0)
const deepError = ref('')
const loading = ref(true)
const metric = ref<MetricQueryResult | null>(null)
const metricLoading = ref(true)
const metricError = ref('')
const metricFallback = ref(false)
const sources = ref<SourceItem[]>([])
const sourceTotal = ref(0)

const okCount = computed(
  () => Object.values(deep.value?.checks ?? {}).filter((item) => item.ok).length
)
const totalChecks = computed(() => Object.keys(deep.value?.checks ?? {}).length)
const checkEntries = computed(() => Object.entries(deep.value?.checks ?? {}))
const passPercent = computed(() =>
  totalChecks.value ? (okCount.value / totalChecks.value) * 100 : undefined
)

/** 按日期升序排列，保证趋势图与明细表时间方向一致 */
const metricRows = computed(() => {
  const rows = [...(metric.value?.rows ?? [])]
  return rows.sort((a, b) => String(a.date ?? '').localeCompare(String(b.date ?? '')))
})
const outputValues = computed(() => metricRows.value.map((row) => Number(row.output_qty ?? 0)))
const totalOutput = computed(() => outputValues.value.reduce((sum, value) => sum + value, 0))
const outputDates = computed(() => metricRows.value.map((row) => String(row.date ?? '')))
const metricPeriod = computed(() => {
  const dates = outputDates.value
  if (!dates.length) return ''
  return dates[0] === dates[dates.length - 1] ? dates[0] : `${dates[0]} ~ ${dates[dates.length - 1]}`
})
const outputTrend = computed(() => {
  const values = outputValues.value
  if (values.length < 2) return undefined
  const last = values[values.length - 1] ?? 0
  const prev = values[values.length - 2] ?? 0
  if (!prev) return { text: '前一日为 0，无可比基数', direction: 'flat' as const }
  const pct = Math.round(((last - prev) / prev) * 100)
  return {
    text: `${pct > 0 ? '+' : ''}${pct}% 环比`,
    direction: pct > 0 ? ('up' as const) : pct < 0 ? ('down' as const) : ('flat' as const)
  }
})

async function loadDeep(): Promise<void> {
  loading.value = true
  deepError.value = ''
  try {
    const result = await fetchDeep()
    deepStatus.value = result.status
    deep.value = result.body.data
  } catch (error) {
    deep.value = null
    deepError.value = error instanceof ApiFailure || error instanceof Error ? error.message : '部署自检不可达'
  } finally {
    loading.value = false
  }
}

async function loadMetric(): Promise<void> {
  metricLoading.value = true
  metricError.value = ''
  metricFallback.value = false
  try {
    let result = await queryMetric('output_qty', { dimensions: ['date'], limit: 7 })
    if (!result.rows?.length) {
      const today = new Date().toISOString().slice(0, 10)
      const fallback = await queryMetric('output_qty', {
        dimensions: ['date'],
        time_range: { start: '2020-01-01', end: today },
        order_by: [{ field: 'date', desc: true }],
        limit: 7
      })
      if (fallback.rows?.length) {
        result = fallback
        metricFallback.value = true
      }
    }
    metric.value = result
  } catch (error) {
    metricError.value = error instanceof ApiFailure ? error.message : '指标查询失败'
  } finally {
    metricLoading.value = false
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
    <div class="page-head">
      <div>
        <h1>首页概览</h1>
        <p>部署自检、近 7 日产量与数据源规模一览。</p>
      </div>
    </div>

    <div class="stat-grid">
      <DhKpiCard
        label="部署自检"
        :value="`${okCount} / ${totalChecks}`"
        :progress="passPercent"
      >
        <span :class="deep ? (deep.all_ok ? 'text-ok' : 'text-warn') : 'muted'">
          {{ deep ? (deep.all_ok ? '全部通过' : `HTTP ${deepStatus}`) : '检测中…' }}
        </span>
      </DhKpiCard>
      <DhKpiCard label="API 版本" :value="deep?.version ?? '—'" foot="VERSION 文件为唯一来源" />
      <DhKpiCard
        :label="metricFallback ? '最近有数据产量' : '近 7 日产量'"
        :value="metricError ? '—' : totalOutput.toLocaleString()"
        :trend="outputTrend"
        :foot="metricError || (metricFallback ? `${metricPeriod} · 行数 ${metric?.row_count ?? 0}` : `行数 ${metric?.row_count ?? 0}`)"
      />
      <DhKpiCard label="数据源" :value="sourceTotal" foot="已登记（未删除）" />
    </div>

    <div class="card">
      <div class="card-head">
        <h2>部署自检明细</h2>
        <div class="card-actions">
          <DhButton icon="refresh" :loading="loading" @click="loadDeep">刷新</DhButton>
        </div>
      </div>

      <DhSkeleton v-if="loading && !deep" variant="table" :rows="10" :delay="0" />
      <div v-else-if="deepError && !deep" class="dh-empty-wrap">
        <DhEmpty title="自检信息不可用" :description="deepError">
          <DhButton icon="refresh" @click="loadDeep">重试</DhButton>
        </DhEmpty>
      </div>
      <DhEmpty
        v-else-if="!checkEntries.length"
        title="暂无自检项"
        description="后端未返回任何部署自检结果。"
      />
      <div v-else class="check-grid">
        <div
          v-for="[key, item] in checkEntries"
          :key="key"
          class="check-item"
          :class="item.ok ? 'ok' : 'fail'"
        >
          <span class="dh-check-key">
            <DhIcon :name="item.ok ? 'check' : 'alert'" :size="14" />
            <DhCode>{{ key }}</DhCode>
          </span>
          <span class="check-detail">{{ item.detail }}</span>
        </div>
      </div>
    </div>

    <div class="card">
      <div class="card-head">
        <h2>产量趋势（output_qty · {{ metricFallback ? '最近有数据 ' + metricRows.length + ' 天' : '近 7 日' }}）</h2>
        <div v-if="metricRows.length" class="card-actions">
          <span class="muted small">{{ metricRows.length }} 天 · 合计 {{ totalOutput.toLocaleString() }}</span>
        </div>
      </div>

      <DhSkeleton v-if="metricLoading && !metric" variant="table" :rows="6" :delay="0" />

      <div v-else-if="metricError" class="dh-banner dh-banner--danger" role="alert">
        <DhIcon name="alert" :size="16" />
        <div class="dh-banner__body">{{ metricError }}</div>
        <div class="dh-banner__actions">
          <DhButton size="sm" @click="loadMetric">重试</DhButton>
        </div>
      </div>

      <DhEmpty
        v-else-if="!metricRows.length"
        title="暂无产量数据"
        description="output_qty 指标暂无近 7 日数据。"
      />

      <template v-else>
        <div v-if="metricFallback" class="dh-banner dh-trend-note" role="status">
          <DhIcon name="alert" :size="16" />
          <div class="dh-banner__body">
            近 7 日暂无新报工，以下展示最近有数据的 {{ metricRows.length }} 天（{{ metricPeriod }}）。
          </div>
        </div>
        <div class="dh-trend-chart">
          <DhSparkline
            :values="outputValues"
            :labels="outputDates"
            type="line"
            :height="120"
            :aria-label="`${metricFallback ? '最近有数据' : '近'} ${metricRows.length} 日产量趋势：${outputDates[0]} 至 ${outputDates[metricRows.length - 1]}`"
          />
        </div>
        <DhTable label="产量趋势明细">
          <table class="table">
            <thead>
              <tr>
                <th scope="col">日期</th>
                <th scope="col" class="num">产量</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="row in metricRows" :key="String(row.date)">
                <td>{{ row.date }}</td>
                <td class="num">{{ Number(row.output_qty ?? 0).toLocaleString() }}</td>
              </tr>
            </tbody>
          </table>
        </DhTable>
      </template>
    </div>
  </section>
</template>

<style scoped>
.dh-empty-wrap {
  padding: var(--dh-space-4) 0;
}

.dh-trend-note {
  margin-bottom: var(--dh-space-3);
}

.dh-check-key {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.check-item.ok .dh-check-key .dh-icon {
  color: var(--dh-color-success);
}

.check-item.fail .dh-check-key .dh-icon {
  color: var(--dh-color-danger);
}

.dh-trend-chart {
  margin-bottom: var(--dh-space-4);
  padding: var(--dh-space-3) var(--dh-space-4);
  border: 1px solid var(--dh-color-border);
  border-radius: var(--dh-radius-md);
  background: var(--dh-color-surface-subtle);
}

.dh-trend-chart :deep(.dh-sparkline) {
  width: 100%;
  height: auto;
  display: block;
}
</style>
