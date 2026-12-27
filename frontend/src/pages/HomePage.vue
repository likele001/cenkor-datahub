<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { RouterLink } from 'vue-router'

import { fetchDeep, type DeepData } from '@/api/health'
import {
  listHomeAlerts,
  listHomeDashboards,
  listHomeDatasets,
  listHomeMetrics,
  listHomeQualityRules,
  listHomeSources,
  type AlertItem,
  type DashboardItem,
  type DatasetItem,
  type MetricItem,
  type QualityRuleItem
} from '@/api/home'
import { ApiFailure } from '@/api/http'
import { queryMetric, type MetricQueryResult } from '@/api/metrics'
import type { SourceItem } from '@/api/sources'
import DhButton from '@/components/ui/DhButton.vue'
import DhEmpty from '@/components/ui/DhEmpty.vue'
import DhIcon from '@/components/ui/DhIcon.vue'
import DhSkeleton from '@/components/ui/DhSkeleton.vue'
import DhTable from '@/components/ui/DhTable.vue'
import type { IconName } from '@/components/ui/icons'
import HomeTrendChart from '@/components/HomeTrendChart.vue'
import { useUserStore } from '@/stores/user'

const user = useUserStore()

type LoadState = 'idle' | 'loading' | 'ready' | 'forbidden' | 'error'
type AssetKey = 'metrics' | 'datasets' | 'dashboards' | 'quality' | 'alerts' | 'sources'

const ASSET_KEYS: AssetKey[] = ['metrics', 'datasets', 'dashboards', 'quality', 'alerts', 'sources']
const ASSET_LABELS: Record<AssetKey, string> = {
  metrics: '指标',
  datasets: '数据集',
  dashboards: '看板',
  quality: '质量规则',
  alerts: '预警规则',
  sources: '数据源'
}
const DOMAIN_LABELS: Record<string, string> = {
  production: '生产制造',
  quality: '质量管理',
  equipment: '设备管理',
  cost: '成本管理',
  warehouse: '仓储物流',
  general: '通用域',
  sales: '销售',
  finance: '财务',
  supply: '供应链'
}

const trendOptions = [
  { value: 7 as const, label: '近 7 日' },
  { value: 30 as const, label: '近 30 日' }
]

const now = ref(new Date())
const refreshing = ref(false)

const deep = ref<DeepData | null>(null)
const deepStatus = ref(0)
const deepError = ref('')
const deepLoading = ref(true)

const metric = ref<MetricQueryResult | null>(null)
const metricLoading = ref(true)
const metricError = ref('')
const metricFallback = ref(false)
const trendDays = ref<7 | 30>(7)
let metricRequestId = 0

const metrics = ref<MetricItem[]>([])
const metricTotal = ref(0)
const datasets = ref<DatasetItem[]>([])
const datasetTotal = ref(0)
const dashboards = ref<DashboardItem[]>([])
const dashboardTotal = ref(0)
const qualityRules = ref<QualityRuleItem[]>([])
const qualityTotal = ref(0)
const alerts = ref<AlertItem[]>([])
const alertsTotal = ref(0)
const sources = ref<SourceItem[]>([])
const sourceTotal = ref(0)

const assetState = reactive<Record<AssetKey, LoadState>>({
  metrics: 'idle',
  datasets: 'idle',
  dashboards: 'idle',
  quality: 'idle',
  alerts: 'idle',
  sources: 'idle'
})

const displayName = computed(() => user.displayName || '管理员')
const greeting = computed(() => {
  const hour = now.value.getHours()
  if (hour < 6) return '夜深了'
  if (hour < 12) return '上午好'
  if (hour < 18) return '下午好'
  return '晚上好'
})
const todayLabel = computed(() => {
  const date = now.value
  const weekday = ['日', '一', '二', '三', '四', '五', '六'][date.getDay()]
  return `${date.getFullYear()}年${date.getMonth() + 1}月${date.getDate()}日 星期${weekday}`
})

const checkEntries = computed(() =>
  Object.entries(deep.value?.checks ?? {}).sort(([a], [b]) => a.localeCompare(b))
)
const okCount = computed(() => checkEntries.value.filter(([, item]) => item.ok).length)
const totalChecks = computed(() => checkEntries.value.length)

const heroHealth = computed<{ status: 'ok' | 'warn' | 'loading'; text: string }>(() => {
  if (deep.value) {
    const failed = totalChecks.value - okCount.value
    return failed === 0
      ? { status: 'ok', text: '全部服务运行正常' }
      : { status: 'warn', text: `${failed} 项自检需关注` }
  }
  if (deepError.value) return { status: 'warn', text: '自检信息暂不可用' }
  return { status: 'loading', text: '正在检查服务状态' }
})

const heroSummary = computed(() => {
  const parts: string[] = []
  if (assetState.sources === 'ready') parts.push(`接入 ${sourceTotal.value} 个数据源`)
  if (assetState.metrics === 'ready') parts.push(`沉淀 ${metricTotal.value} 个指标`)
  if (assetState.dashboards === 'ready') parts.push(`维护 ${dashboardTotal.value} 个看板`)
  return parts.length ? `平台已${parts.join('、')}` : '正在汇总平台资产'
})

const primaryAction = computed(() => {
  if (user.has('datahub:metric:read')) {
    return { to: '/ext/metric-engine/metric', label: '进入指标工作台' }
  }
  if (user.has('datahub:source:read')) return { to: '/source', label: '查看数据源' }
  return null
})

const metricRows = computed(() => {
  const rows = metric.value?.rows ?? []
  return rows
    .map((row) => ({
      label: String(row.date ?? ''),
      value: Number(row.output_qty ?? 0)
    }))
    .sort((a, b) => a.label.localeCompare(b.label))
})
const totalOutput = computed(() => metricRows.value.reduce((sum, row) => sum + row.value, 0))
const avgOutput = computed(() =>
  metricRows.value.length ? Math.round(totalOutput.value / metricRows.value.length) : 0
)
const peakPoint = computed(() => {
  const rows = metricRows.value
  if (!rows.length) return null
  let peak = rows[0]!
  for (const row of rows) {
    if (row.value > peak.value) peak = row
  }
  return { date: peak.label, qty: peak.value }
})
const latestPoint = computed(() => {
  const rows = metricRows.value
  if (!rows.length) return null
  const latest = rows[rows.length - 1]!
  return { date: latest.label, qty: latest.value }
})
const metricPeriod = computed(() => {
  const dates = metricRows.value.map((row) => row.label)
  if (!dates.length) return ''
  return dates[0] === dates[dates.length - 1] ? dates[0] : `${dates[0]} ~ ${dates[dates.length - 1]}`
})
const outputTrend = computed(() => {
  const rows = metricRows.value
  if (rows.length < 2) return null
  const last = rows[rows.length - 1]!.value
  const prev = rows[rows.length - 2]!.value
  if (!prev) return { text: '前一日为 0，无可比基数', direction: 'flat' as const }
  const pct = Math.round(((last - prev) / prev) * 100)
  return {
    text: `较前一日 ${pct > 0 ? '+' : ''}${pct}%`,
    direction: pct > 0 ? ('up' as const) : pct < 0 ? ('down' as const) : ('flat' as const)
  }
})
const trendLabel = computed(() => (trendDays.value === 7 ? '近 7 日' : '近 30 日'))

const publishedMetricCount = computed(
  () => metrics.value.filter((item) => item.status === 'published').length
)
const domainBars = computed(() => {
  const counts = new Map<string, number>()
  for (const item of metrics.value) {
    const domain = item.business_domain || 'other'
    counts.set(domain, (counts.get(domain) ?? 0) + 1)
  }
  const rows = [...counts.entries()].sort((a, b) => b[1] - a[1])
  const max = rows[0]?.[1] ?? 1
  return rows.map(([domain, count], index) => ({
    domain,
    label: DOMAIN_LABELS[domain] ?? domain,
    count,
    height: Math.max(12, Math.round((count / max) * 122)),
    color: `var(--dh-viz-${(index % 8) + 1})`
  }))
})
const topDomain = computed(() => domainBars.value[0] ?? null)

const activeSources = computed(
  () => sources.value.filter((item) => item.status === 'active').length
)
const totalJobs = computed(() => sources.value.reduce((sum, item) => sum + Number(item.job_count || 0), 0))
const materializedCount = computed(
  () => datasets.value.filter((item) => item.refresh_mode === 'materialized').length
)
const inlineDatasetCount = computed(() => datasets.value.length - materializedCount.value)
const publishedDashboards = computed(
  () => dashboards.value.filter((item) => item.status === 'published').length
)
const screenDashboards = computed(() => dashboards.value.filter((item) => item.mode === 'screen').length)
const normalDashboards = computed(() => dashboards.value.length - screenDashboards.value)
const enabledQuality = computed(() => qualityRules.value.filter((item) => item.enabled).length)
const errorQuality = computed(
  () => qualityRules.value.filter((item) => item.severity === 'error').length
)
const warnQuality = computed(
  () => qualityRules.value.filter((item) => item.severity === 'warn').length
)
const enabledAlerts = computed(() => alerts.value.filter((item) => item.enabled).length)

function assetValue(key: AssetKey, value: number): string {
  return assetState[key] === 'ready' ? value.toLocaleString('zh-CN') : '—'
}

function assetFoot(key: AssetKey, readyFoot: string): string {
  const state = assetState[key]
  if (state === 'ready') return readyFoot
  if (state === 'loading' || state === 'idle') return '加载中…'
  if (state === 'forbidden') return '当前账号无查看权限'
  return '加载失败'
}

const metricPublishedFoot = computed(() => {
  if (!metricTotal.value) return '暂无指标'
  if (publishedMetricCount.value === metricTotal.value) {
    return `全部已发布 · ${domainBars.value.length} 个业务域`
  }
  return `已发布 ${publishedMetricCount.value} / ${metricTotal.value} · ${domainBars.value.length} 个业务域`
})

const healthKpiValue = computed(() =>
  deep.value && totalChecks.value ? `${okCount.value} / ${totalChecks.value}` : '—'
)
const healthKpiFoot = computed(() => {
  if (deepLoading.value && !deep.value) return '检测中…'
  if (!deep.value) return deepError.value ? '自检信息不可用' : '检测中…'
  const version = deep.value.version ? ` · v${deep.value.version}` : ''
  return deep.value.all_ok
    ? `全部通过${version}`
    : `${totalChecks.value - okCount.value} 项需关注${version}`
})

const kpis = computed<
  { key: string; label: string; icon: IconName; tone: string; value: string; foot: string }[]
>(() => [
  {
    key: 'metrics',
    label: '指标总数',
    icon: 'gauge',
    tone: 'purple',
    value: assetValue('metrics', metricTotal.value),
    foot: assetFoot('metrics', metricPublishedFoot.value)
  },
  {
    key: 'sources',
    label: '数据源',
    icon: 'database',
    tone: 'blue',
    value: assetValue('sources', sourceTotal.value),
    foot: assetFoot('sources', `正常 ${activeSources.value} 个 · 同步作业 ${totalJobs.value} 个`)
  },
  {
    key: 'datasets',
    label: '数据集',
    icon: 'layers',
    tone: 'teal',
    value: assetValue('datasets', datasetTotal.value),
    foot: assetFoot('datasets', `物化 ${materializedCount.value} · 内联 ${inlineDatasetCount.value}`)
  },
  {
    key: 'dashboards',
    label: '看板',
    icon: 'chart',
    tone: 'amber',
    value: assetValue('dashboards', dashboardTotal.value),
    foot: assetFoot('dashboards', `已发布 ${publishedDashboards.value} · 大屏 ${screenDashboards.value}`)
  },
  {
    key: 'quality',
    label: '质量规则',
    icon: 'shield',
    tone: 'green',
    value: assetValue('quality', qualityTotal.value),
    foot: assetFoot('quality', `已启用 ${enabledQuality.value} · 错误级 ${errorQuality.value}`)
  },
  {
    key: 'health',
    label: '部署自检',
    icon: 'activity',
    tone: 'cyan',
    value: healthKpiValue.value,
    foot: healthKpiFoot.value
  }
])

interface ActivityItem {
  id: string
  time: string
  title: string
  desc: string
  route: string
  icon: IconName
  color: string
}

const activities = computed<ActivityItem[]>(() => {
  const pool: ActivityItem[] = []
  const byTimeDesc = (a: { updated_at?: string | null }, b: { updated_at?: string | null }) =>
    String(b.updated_at ?? '').localeCompare(String(a.updated_at ?? ''))

  if (assetState.metrics === 'ready') {
    metrics.value
      .filter((item) => Boolean(item.updated_at))
      .slice()
      .sort(byTimeDesc)
      .slice(0, 3)
      .forEach((item) => {
        pool.push({
          id: `metric:${item.key}`,
          time: item.updated_at ?? '',
          title: item.name,
          desc: `指标 · ${DOMAIN_LABELS[item.business_domain] ?? (item.business_domain || '未分类')} · v${item.current_version}`,
          route: '/ext/metric-engine/metric',
          icon: 'gauge',
          color: 'var(--dh-viz-4)'
        })
      })
  }
  if (assetState.datasets === 'ready') {
    datasets.value
      .filter((item) => Boolean(item.updated_at))
      .slice()
      .sort(byTimeDesc)
      .slice(0, 3)
      .forEach((item) => {
        pool.push({
          id: `dataset:${item.key}`,
          time: item.updated_at ?? '',
          title: item.name,
          desc: `数据集 · ${item.refresh_mode === 'materialized' ? '物化' : '内联'}`,
          route: '/ext/metric-engine/dataset',
          icon: 'layers',
          color: 'var(--dh-viz-1)'
        })
      })
  }
  if (assetState.dashboards === 'ready') {
    dashboards.value
      .filter((item) => Boolean(item.updated_at))
      .slice()
      .sort(byTimeDesc)
      .slice(0, 3)
      .forEach((item) => {
        pool.push({
          id: `dashboard:${item.key}`,
          time: item.updated_at ?? '',
          title: item.name,
          desc: `看板 · ${item.mode === 'screen' ? '大屏' : '普通看板'} · ${item.status === 'published' ? '已发布' : '草稿'}`,
          route: '/ext/dashboard-studio/studio',
          icon: 'chart',
          color: 'var(--dh-viz-3)'
        })
      })
  }
  if (assetState.quality === 'ready') {
    qualityRules.value
      .filter((item) => Boolean(item.updated_at))
      .slice()
      .sort(byTimeDesc)
      .slice(0, 2)
      .forEach((item) => {
        pool.push({
          id: `quality:${item.key}`,
          time: item.updated_at ?? '',
          title: item.name,
          desc: `质量规则 · ${item.enabled ? '已启用' : '未启用'}`,
          route: '/ext/governance/quality',
          icon: 'shield',
          color: 'var(--dh-viz-6)'
        })
      })
  }
  if (assetState.sources === 'ready') {
    sources.value
      .filter((item) => Boolean(item.updated_at))
      .slice()
      .sort(byTimeDesc)
      .slice(0, 2)
      .forEach((item) => {
        pool.push({
          id: `source:${item.key}`,
          time: item.updated_at ?? '',
          title: item.name,
          desc: `数据源 · ${item.source_type.toUpperCase()}`,
          route: '/source',
          icon: 'database',
          color: 'var(--dh-viz-2)'
        })
      })
  }

  pool.sort((a, b) => b.time.localeCompare(a.time))
  return pool.slice(0, 6)
})

const assetsInitialLoading = computed(() =>
  ASSET_KEYS.every((key) => assetState[key] === 'idle' || assetState[key] === 'loading')
)

const failedAssets = computed(() =>
  ASSET_KEYS.filter((key) => assetState[key] === 'error').map((key) => ASSET_LABELS[key])
)

const quickLinks = computed(() => {
  const all: {
    path: string
    title: string
    desc: string
    icon: IconName
    color: string
    permission: string
  }[] = [
    {
      path: '/source',
      title: '数据源',
      desc: '接入业务数据源',
      icon: 'database',
      color: 'var(--dh-viz-2)',
      permission: 'datahub:source:read'
    },
    {
      path: '/ext/metric-engine/metric',
      title: '指标工作台',
      desc: '指标口径与版本',
      icon: 'gauge',
      color: 'var(--dh-viz-4)',
      permission: 'datahub:metric:read'
    },
    {
      path: '/ext/dashboard-studio/studio',
      title: '看板工作室',
      desc: '看板编排与发布',
      icon: 'chart',
      color: 'var(--dh-viz-3)',
      permission: 'datahub:dashboard:read'
    },
    {
      path: '/ext/governance/quality',
      title: '质量规则',
      desc: '校验与质量告警',
      icon: 'shield',
      color: 'var(--dh-viz-6)',
      permission: 'datahub:quality:read'
    },
    {
      path: '/ext/governance/lineage',
      title: '数据血缘',
      desc: '链路追踪分析',
      icon: 'share',
      color: 'var(--dh-viz-1)',
      permission: 'datahub:catalog:read'
    },
    {
      path: '/ai',
      title: 'AI 问数',
      desc: '自然语言查指标',
      icon: 'sparkles',
      color: 'var(--dh-viz-8)',
      permission: 'datahub:ai:query'
    }
  ]
  return all.filter((item) => user.has(item.permission))
})

interface AssetRow {
  key: AssetKey
  label: string
  icon: IconName
  color: string
  route: string
  visible: boolean
  total: number | null
  effective: number | null
  note: string
  percent: number
}

const assetRows = computed<AssetRow[]>(() => {
  function stateNote(key: AssetKey, readyNote: string): string {
    const state = assetState[key]
    if (state === 'ready') return readyNote
    if (state === 'loading' || state === 'idle') return '加载中…'
    if (state === 'forbidden') return '当前账号无查看权限'
    return '加载失败'
  }
  function build(
    key: AssetKey,
    permission: string,
    meta: { label: string; icon: IconName; color: string; route: string },
    total: number,
    effective: number,
    note: string
  ): AssetRow {
    const ready = assetState[key] === 'ready'
    const percent = ready && total > 0 ? Math.round((effective / total) * 100) : 0
    return {
      key,
      ...meta,
      visible: user.has(permission),
      total: ready ? total : null,
      effective: ready ? effective : null,
      note: stateNote(key, note),
      percent: Math.min(100, Math.max(0, percent))
    }
  }
  return [
    build(
      'metrics',
      'datahub:metric:read',
      {
        label: '指标',
        icon: 'gauge',
        color: 'var(--dh-viz-4)',
        route: '/ext/metric-engine/metric'
      },
      metricTotal.value,
      publishedMetricCount.value,
      `业务域 ${domainBars.value.length} 个 · 已发布 ${publishedMetricCount.value} 个`
    ),
    build(
      'datasets',
      'datahub:dataset:read',
      {
        label: '数据集',
        icon: 'layers',
        color: 'var(--dh-viz-1)',
        route: '/ext/metric-engine/dataset'
      },
      datasetTotal.value,
      datasets.value.filter((item) => item.status === 'active').length,
      `物化 ${materializedCount.value} · 内联 ${inlineDatasetCount.value}`
    ),
    build(
      'dashboards',
      'datahub:dashboard:read',
      {
        label: '看板',
        icon: 'chart',
        color: 'var(--dh-viz-3)',
        route: '/ext/dashboard-studio/studio'
      },
      dashboardTotal.value,
      publishedDashboards.value,
      `普通 ${normalDashboards.value} · 大屏 ${screenDashboards.value}`
    ),
    build(
      'quality',
      'datahub:quality:read',
      {
        label: '质量规则',
        icon: 'shield',
        color: 'var(--dh-viz-6)',
        route: '/ext/governance/quality'
      },
      qualityTotal.value,
      enabledQuality.value,
      `错误级 ${errorQuality.value} · 警告级 ${warnQuality.value}`
    ),
    build(
      'alerts',
      'datahub:dashboard:read',
      {
        label: '预警规则',
        icon: 'alert',
        color: 'var(--dh-viz-5)',
        route: '/ext/dashboard-studio/alert'
      },
      alertsTotal.value,
      enabledAlerts.value,
      `已启用 ${enabledAlerts.value} · 停用 ${Math.max(0, alertsTotal.value - enabledAlerts.value)}`
    ),
    build(
      'sources',
      'datahub:source:read',
      {
        label: '数据源',
        icon: 'database',
        color: 'var(--dh-viz-2)',
        route: '/source'
      },
      sourceTotal.value,
      activeSources.value,
      `同步作业 ${totalJobs.value} 个`
    )
  ]
})

function progressTone(percent: number): 'ok' | 'warn' | 'muted' {
  if (percent >= 80) return 'ok'
  if (percent > 0) return 'warn'
  return 'muted'
}

function relativeTime(iso: string): string {
  if (!iso) return ''
  const timestamp = new Date(iso).getTime()
  if (!Number.isFinite(timestamp)) return iso.slice(0, 10)
  const diff = Math.max(0, Date.now() - timestamp)
  if (diff < 60_000) return '刚刚'
  if (diff < 3_600_000) return `${Math.floor(diff / 60_000)} 分钟前`
  if (diff < 86_400_000) return `${Math.floor(diff / 3_600_000)} 小时前`
  if (diff < 172_800_000) return '昨天'
  if (diff < 7 * 86_400_000) return `${Math.floor(diff / 86_400_000)} 天前`
  return iso.slice(0, 10)
}

async function loadDeep(): Promise<void> {
  deepLoading.value = true
  deepError.value = ''
  try {
    const result = await fetchDeep()
    deepStatus.value = result.status
    const data = result.body?.data
    if (!data || !data.checks) throw new Error(`部署自检返回异常（HTTP ${result.status}）`)
    deep.value = data
  } catch (error) {
    deep.value = null
    deepError.value =
      error instanceof ApiFailure || error instanceof Error ? error.message : '部署自检不可达'
  } finally {
    deepLoading.value = false
  }
}

async function loadMetric(): Promise<void> {
  const requestId = ++metricRequestId
  const days = trendDays.value
  metricLoading.value = true
  metricError.value = ''
  metricFallback.value = false
  if (!user.has('datahub:metric:read')) {
    metric.value = null
    metricError.value = '当前账号无指标查看权限'
    metricLoading.value = false
    return
  }
  try {
    let result = await queryMetric('output_qty', { dimensions: ['date'], limit: days })
    if (!result.rows?.length) {
      const today = new Date().toISOString().slice(0, 10)
      const fallback = await queryMetric('output_qty', {
        dimensions: ['date'],
        time_range: { start: '2020-01-01', end: today },
        order_by: [{ field: 'date', desc: true }],
        limit: days
      })
      if (fallback.rows?.length) {
        result = fallback
        metricFallback.value = true
      }
    }
    if (requestId !== metricRequestId) return
    metric.value = result
  } catch (error) {
    if (requestId !== metricRequestId) return
    metric.value = null
    metricError.value = error instanceof ApiFailure ? error.message : '指标查询失败'
  } finally {
    if (requestId === metricRequestId) metricLoading.value = false
  }
}

async function runAsset<T>(
  key: AssetKey,
  permission: string,
  loader: () => Promise<T>,
  apply: (result: T) => void
): Promise<void> {
  if (!user.has(permission)) {
    assetState[key] = 'forbidden'
    return
  }
  assetState[key] = 'loading'
  try {
    const result = await loader()
    apply(result)
    assetState[key] = 'ready'
  } catch {
    assetState[key] = 'error'
  }
}

async function loadAssets(): Promise<void> {
  await Promise.allSettled([
    runAsset('metrics', 'datahub:metric:read', listHomeMetrics, (result) => {
      metrics.value = result.items ?? []
      metricTotal.value = result.total ?? metrics.value.length
    }),
    runAsset('datasets', 'datahub:dataset:read', listHomeDatasets, (result) => {
      datasets.value = result.items ?? []
      datasetTotal.value = result.total ?? datasets.value.length
    }),
    runAsset('dashboards', 'datahub:dashboard:read', listHomeDashboards, (result) => {
      dashboards.value = result.items ?? []
      dashboardTotal.value = result.total ?? dashboards.value.length
    }),
    runAsset('quality', 'datahub:quality:read', listHomeQualityRules, (result) => {
      qualityRules.value = result.items ?? []
      qualityTotal.value = result.total ?? qualityRules.value.length
    }),
    runAsset('alerts', 'datahub:dashboard:read', listHomeAlerts, (result) => {
      alerts.value = result.items ?? []
      alertsTotal.value = result.total ?? alerts.value.length
    }),
    runAsset('sources', 'datahub:source:read', listHomeSources, (result) => {
      sources.value = result.items ?? []
      sourceTotal.value = result.total ?? sources.value.length
    })
  ])
}

async function refreshAll(): Promise<void> {
  if (refreshing.value) return
  now.value = new Date()
  refreshing.value = true
  try {
    await Promise.allSettled([loadDeep(), loadMetric(), loadAssets()])
  } finally {
    refreshing.value = false
  }
}

function setTrendDays(days: 7 | 30): void {
  if (trendDays.value === days) return
  trendDays.value = days
  void loadMetric()
}

onMounted(() => {
  void refreshAll()
})
</script>

<template>
  <section class="page home-page">
    <section class="home-hero">
      <div class="home-hero__content">
        <div class="home-hero__eyebrow">
          <span class="home-hero__pulse" :class="`is-${heroHealth.status}`" aria-hidden="true"></span>
          <span>Cenkor DataHub · 制造业数据中台</span>
          <span v-if="deep?.version" class="home-hero__version">v{{ deep.version }}</span>
        </div>
        <h1>{{ greeting }}，{{ displayName }}</h1>
        <p class="home-hero__desc">
          {{ todayLabel }} · {{ heroSummary }}，<strong>{{ heroHealth.text }}</strong>。
        </p>
        <div class="home-hero__actions">
          <RouterLink v-if="primaryAction" :to="primaryAction.to" class="hero-btn hero-btn--primary">
            {{ primaryAction.label }}
            <DhIcon name="chevron-right" :size="16" />
          </RouterLink>
          <button
            type="button"
            class="hero-btn hero-btn--ghost"
            :disabled="refreshing"
            @click="refreshAll"
          >
            <DhIcon name="refresh" :size="15" :class="{ 'is-spinning': refreshing }" />
            {{ refreshing ? '刷新中…' : '刷新数据' }}
          </button>
        </div>
      </div>

      <div class="hero-visual" aria-hidden="true">
        <svg class="hero-visual__svg" viewBox="0 0 360 200">
          <circle cx="196" cy="98" r="86" class="hv-ring" />
          <circle cx="196" cy="98" r="58" class="hv-ring hv-ring--inner" />
          <circle cx="196" cy="98" r="30" class="hv-ring hv-ring--core" />
          <g class="hv-links">
            <path d="M196 98 L122 52" />
            <path d="M196 98 L274 62" />
            <path d="M196 98 L292 130" />
            <path d="M196 98 L230 168" />
            <path d="M196 98 L132 154" />
            <path d="M196 98 L90 108" />
            <path d="M122 52 L274 62" class="hv-link--soft" />
            <path d="M132 154 L230 168" class="hv-link--soft" />
          </g>
          <g class="hv-nodes">
            <circle cx="196" cy="98" r="9" class="hv-node hv-node--core" />
            <circle cx="122" cy="52" r="5" />
            <circle cx="274" cy="62" r="5" class="hv-node--blue" />
            <circle cx="292" cy="130" r="4.5" />
            <circle cx="230" cy="168" r="4.5" class="hv-node--blue" />
            <circle cx="132" cy="154" r="5" />
            <circle cx="90" cy="108" r="4.5" />
          </g>
          <g class="hv-bars">
            <rect x="28" y="148" width="12" height="28" rx="3" />
            <rect x="47" y="132" width="12" height="44" rx="3" class="hv-bar--soft" />
            <rect x="66" y="116" width="12" height="60" rx="3" />
            <rect x="85" y="140" width="12" height="36" rx="3" class="hv-bar--soft" />
          </g>
        </svg>
        <div class="hero-visual__chips">
          <span>指标 {{ assetState.metrics === 'ready' ? metricTotal : '—' }}</span>
          <span>看板 {{ assetState.dashboards === 'ready' ? dashboardTotal : '—' }}</span>
          <span>自检 {{ deep ? `${okCount}/${totalChecks}` : '—' }}</span>
        </div>
      </div>
    </section>

    <div class="home-kpi-grid">
      <article
        v-for="kpi in kpis"
        :key="kpi.key"
        class="home-kpi"
        :class="`home-kpi--${kpi.tone}`"
      >
        <div class="home-kpi__head">
          <span class="home-kpi__icon"><DhIcon :name="kpi.icon" :size="17" /></span>
          <span class="home-kpi__label">{{ kpi.label }}</span>
        </div>
        <div class="home-kpi__value">{{ kpi.value }}</div>
        <div class="home-kpi__foot" :title="kpi.foot">{{ kpi.foot }}</div>
      </article>
    </div>

    <div v-if="failedAssets.length" class="dh-banner dh-banner--warn home-asset-warn" role="status">
      <DhIcon name="alert" :size="16" />
      <div class="dh-banner__body">
        部分资产统计加载失败（{{ failedAssets.join('、') }}），已展示其余可用数据。
      </div>
      <div class="dh-banner__actions">
        <DhButton size="sm" icon="refresh" @click="loadAssets">重试</DhButton>
      </div>
    </div>

    <div class="home-main-grid">
      <section class="card home-trend-card">
        <header class="card-head home-card-head">
          <div>
            <div class="home-title-row">
              <h2>产量趋势</h2>
              <span class="home-code-chip">output_qty</span>
            </div>
            <p class="home-subtitle">
              {{ trendLabel }} · 按日汇总<template v-if="metricRows.length"> · 有数据 {{ metricRows.length }} 天</template>
            </p>
          </div>
          <div class="card-actions">
            <div class="home-segment" role="group" aria-label="趋势时间范围">
              <button
                v-for="option in trendOptions"
                :key="option.value"
                type="button"
                class="home-segment__btn"
                :class="{ 'is-active': trendDays === option.value }"
                :aria-pressed="trendDays === option.value"
                :disabled="metricLoading"
                @click="setTrendDays(option.value)"
              >
                {{ option.label }}
              </button>
            </div>
          </div>
        </header>

        <DhSkeleton v-if="metricLoading && !metric" variant="table" :rows="7" :delay="0" />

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
          description="output_qty 指标暂无可用日数据。"
        />

        <template v-else>
          <div class="home-trend-summary">
            <div class="home-trend-stat">
              <span>区间合计</span>
              <strong>{{ totalOutput.toLocaleString('zh-CN') }}<small>件</small></strong>
            </div>
            <div class="home-trend-stat">
              <span>日均产量</span>
              <strong>{{ avgOutput.toLocaleString('zh-CN') }}<small>件</small></strong>
            </div>
            <div class="home-trend-stat">
              <span>峰值日</span>
              <strong>
                {{ peakPoint ? peakPoint.qty.toLocaleString('zh-CN') : '—' }}
                <small v-if="peakPoint">件 · {{ peakPoint.date }}</small>
              </strong>
            </div>
            <div class="home-trend-stat">
              <span>最新日</span>
              <strong>
                {{ latestPoint ? latestPoint.qty.toLocaleString('zh-CN') : '—' }}
                <small v-if="latestPoint">件 · {{ latestPoint.date }}</small>
              </strong>
            </div>
            <span
              v-if="outputTrend"
              class="home-trend-pill"
              :class="`is-${outputTrend.direction}`"
            >
              {{ outputTrend.text }}
            </span>
          </div>

          <div v-if="metricFallback" class="dh-banner dh-trend-note" role="status">
            <DhIcon name="alert" :size="16" />
            <div class="dh-banner__body">
              所选范围内暂无新报工，以下展示最近有数据的 {{ metricRows.length }} 天（{{ metricPeriod }}）。
            </div>
          </div>

          <div class="home-trend-chart" :class="{ 'is-loading': metricLoading }">
            <HomeTrendChart :points="metricRows" unit="件" />
          </div>

          <details class="home-details">
            <summary>查看每日明细（{{ metricRows.length }} 天）</summary>
            <DhTable label="产量趋势明细">
              <table class="table">
                <thead>
                  <tr>
                    <th scope="col">日期</th>
                    <th scope="col" class="num">产量（件）</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="row in metricRows" :key="row.label">
                    <td>{{ row.label }}</td>
                    <td class="num">{{ row.value.toLocaleString('zh-CN') }}</td>
                  </tr>
                </tbody>
              </table>
            </DhTable>
          </details>
        </template>
      </section>

      <div class="home-side-stack">
        <section class="card home-activity-card">
          <header class="card-head home-card-head">
            <div>
              <h2>最近资产更新</h2>
              <p class="home-subtitle">指标、数据集、看板与质量规则的最新维护</p>
            </div>
            <span v-if="activities.length" class="home-count-badge">{{ activities.length }} 条</span>
          </header>

          <DhSkeleton v-if="assetsInitialLoading" variant="text" :rows="6" :delay="0" />
          <DhEmpty
            v-else-if="!activities.length"
            title="暂无更新记录"
            description="资产创建或修改后会显示在这里。"
          />
          <ol v-else class="home-activity-list">
            <li v-for="item in activities" :key="item.id">
              <RouterLink :to="item.route" class="home-activity-item">
                <span class="home-activity-icon" :style="{ color: item.color }">
                  <DhIcon :name="item.icon" :size="15" />
                </span>
                <span class="home-activity-body">
                  <strong>{{ item.title }}</strong>
                  <small>{{ item.desc }}</small>
                </span>
                <time class="home-activity-time" :datetime="item.time">
                  {{ relativeTime(item.time) }}
                </time>
              </RouterLink>
            </li>
          </ol>
        </section>

        <section class="card home-quick-card">
          <header class="card-head home-card-head">
            <div>
              <h2>常用入口</h2>
              <p class="home-subtitle">按当前账号权限展示</p>
            </div>
          </header>
          <div v-if="quickLinks.length" class="home-quick-grid">
            <RouterLink
              v-for="link in quickLinks"
              :key="link.path"
              :to="link.path"
              class="home-quick-item"
            >
              <span class="home-quick-icon" :style="{ color: link.color }">
                <DhIcon :name="link.icon" :size="16" />
              </span>
              <span class="home-quick-body">
                <strong>{{ link.title }}</strong>
                <small>{{ link.desc }}</small>
              </span>
            </RouterLink>
          </div>
          <DhEmpty
            v-else
            title="暂无可用入口"
            description="当前账号尚未授权任何功能菜单。"
          />
        </section>
      </div>

      <section class="card home-domain-card">
        <header class="card-head home-card-head">
          <div>
            <h2>指标域分布</h2>
            <p class="home-subtitle">
              按业务域统计指标数量<template v-if="assetState.metrics === 'ready'"> · 共 {{ metricTotal }} 个</template>
            </p>
          </div>
          <span v-if="assetState.metrics === 'ready' && domainBars.length" class="home-count-badge">
            {{ domainBars.length }} 个域
          </span>
        </header>

        <DhSkeleton
          v-if="(assetState.metrics === 'loading' || assetState.metrics === 'idle') && !domainBars.length"
          variant="table"
          :rows="5"
          :delay="0"
        />
        <DhEmpty
          v-else-if="assetState.metrics === 'forbidden'"
          title="无指标查看权限"
          description="当前账号未授权查看指标资产。"
        />
        <DhEmpty
          v-else-if="assetState.metrics === 'error'"
          title="指标分布加载失败"
          description="请稍后重试或检查指标服务状态。"
        />
        <DhEmpty
          v-else-if="!domainBars.length"
          title="暂无指标数据"
          description="创建指标后，这里会按业务域展示分布。"
        />
        <template v-else>
          <div
            class="home-domain-chart"
            role="img"
            :aria-label="`指标域分布：${domainBars.map((item) => `${item.label} ${item.count} 个`).join('，')}`"
          >
            <div class="home-domain-grid" aria-hidden="true">
              <span></span><span></span><span></span><span></span>
            </div>
            <div v-for="item in domainBars" :key="item.domain" class="home-domain-col">
              <div class="home-domain-plot">
                <div class="home-domain-bar-wrap" :style="{ height: `${item.height}px` }">
                  <span class="home-domain-count">{{ item.count }}</span>
                  <div class="home-domain-bar" :style="{ background: item.color }"></div>
                </div>
              </div>
              <span class="home-domain-label" :title="item.label">{{ item.label }}</span>
            </div>
          </div>
          <div class="home-domain-foot">
            <span><i class="home-dot home-dot--ok"></i> 已发布 {{ publishedMetricCount }} / {{ metricTotal }}</span>
            <span v-if="topDomain">占比最高：{{ topDomain.label }}（{{ topDomain.count }} 个）</span>
          </div>
        </template>
      </section>

      <section class="card home-assets-card">
        <header class="card-head home-card-head">
          <div>
            <h2>平台资产运行概览</h2>
            <p class="home-subtitle">各类资产总量、有效状态与快捷入口</p>
          </div>
        </header>

        <DhTable label="平台资产运行概览">
          <table class="table home-asset-table">
            <thead>
              <tr>
                <th scope="col">资产类型</th>
                <th scope="col" class="num">总量</th>
                <th scope="col" class="num">已发布 / 启用</th>
                <th scope="col">有效率</th>
                <th scope="col" class="home-col-note">说明</th>
                <th scope="col"><span class="home-visually-hidden">入口</span></th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="row in assetRows" :key="row.key">
                <td>
                  <span class="home-asset-name">
                    <span class="home-asset-icon" :style="{ color: row.color }">
                      <DhIcon :name="row.icon" :size="15" />
                    </span>
                    <strong>{{ row.label }}</strong>
                  </span>
                </td>
                <td class="num">{{ row.total ?? '—' }}</td>
                <td class="num">{{ row.effective ?? '—' }}</td>
                <td>
                  <div v-if="row.total !== null" class="home-progress">
                    <div class="home-progress__track">
                      <span
                        class="home-progress__bar"
                        :class="`is-${progressTone(row.percent)}`"
                        :style="{ width: `${row.percent}%` }"
                      ></span>
                    </div>
                    <span class="home-progress__text">{{ row.percent }}%</span>
                  </div>
                  <span v-else class="muted">—</span>
                </td>
                <td class="home-col-note muted small">{{ row.note }}</td>
                <td class="home-col-link">
                  <RouterLink
                    v-if="row.visible && row.total !== null"
                    :to="row.route"
                    class="home-asset-link"
                    :aria-label="`进入${row.label}`"
                    :title="`进入${row.label}`"
                  >
                    <DhIcon name="chevron-right" :size="16" />
                  </RouterLink>
                </td>
              </tr>
            </tbody>
          </table>
        </DhTable>
      </section>
    </div>

    <section class="card home-health-card">
      <header class="card-head home-card-head">
        <div>
          <h2>部署自检明细</h2>
          <p class="home-subtitle">后端服务、存储、扩展加载与关键链路健康状态</p>
        </div>
        <div class="card-actions">
          <span
            v-if="deep"
            class="home-health-pill"
            :class="deep.all_ok ? 'is-ok' : 'is-warn'"
          >
            <i aria-hidden="true"></i>
            {{ deep.all_ok ? '全部通过' : `${totalChecks - okCount} 项需关注` }} · {{ okCount }} / {{ totalChecks }}
          </span>
          <DhButton icon="refresh" size="sm" :loading="deepLoading" @click="loadDeep">
            刷新
          </DhButton>
        </div>
      </header>

      <DhSkeleton v-if="deepLoading && !deep" variant="table" :rows="6" :delay="0" />
      <div v-else-if="deepError && !deep" class="dh-banner dh-banner--danger" role="alert">
        <DhIcon name="alert" :size="16" />
        <div class="dh-banner__body">{{ deepError }}</div>
        <div class="dh-banner__actions">
          <DhButton size="sm" @click="loadDeep">重试</DhButton>
        </div>
      </div>
      <DhEmpty
        v-else-if="!checkEntries.length"
        title="暂无自检项"
        description="后端未返回任何部署自检结果。"
      />
      <div v-else class="home-check-grid">
        <div
          v-for="[key, item] in checkEntries"
          :key="key"
          class="home-check"
          :class="item.ok ? 'is-ok' : 'is-fail'"
          :title="item.detail"
        >
          <span class="home-check__icon">
            <DhIcon :name="item.ok ? 'check' : 'alert'" :size="13" />
          </span>
          <span class="home-check__body">
            <strong>{{ key }}</strong>
            <span>{{ item.detail }}</span>
          </span>
        </div>
      </div>
    </section>
  </section>
</template>

<style scoped>
.home-page {
  gap: var(--dh-space-5);
}

/* ---------- Hero ---------- */
.home-hero {
  position: relative;
  display: grid;
  grid-template-columns: minmax(0, 1.55fr) minmax(250px, 0.85fr);
  gap: var(--dh-space-5);
  align-items: center;
  padding: 28px 30px;
  overflow: hidden;
  color: var(--dh-white);
  background: linear-gradient(135deg, var(--dh-ink-950) 0%, var(--dh-ink-800) 52%, var(--dh-cobalt-800) 100%);
  border: 1px solid var(--dh-ink-border);
  border-radius: var(--dh-radius-lg);
  box-shadow: var(--dh-shadow-2);
}

.home-hero::after {
  position: absolute;
  top: -160px;
  right: -110px;
  width: 440px;
  height: 440px;
  pointer-events: none;
  content: '';
  background: radial-gradient(circle, var(--dh-ink-glow), transparent 68%);
}

.home-hero__content {
  position: relative;
  z-index: 1;
  min-width: 0;
}

.home-hero__eyebrow {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  font-size: 11px;
  font-weight: 600;
  line-height: 16px;
  color: var(--dh-cobalt-200);
  text-transform: uppercase;
  letter-spacing: 0.08em;
}

.home-hero__pulse {
  position: relative;
  width: 8px;
  height: 8px;
  flex-shrink: 0;
  border-radius: 50%;
  background: var(--dh-cobalt-300);
}

.home-hero__pulse::after {
  position: absolute;
  inset: -4px;
  content: '';
  border: 2px solid currentColor;
  border-radius: 50%;
  opacity: 0.45;
  animation: home-pulse 2s ease-out infinite;
}

.home-hero__pulse.is-warn {
  color: var(--dh-color-warning-solid);
  background: var(--dh-color-warning-solid);
}

.home-hero__pulse.is-loading {
  color: var(--dh-ink-muted);
  background: var(--dh-ink-muted);
}

.home-hero__version {
  padding: 1px 7px;
  font-family: var(--dh-font-mono);
  font-size: 10.5px;
  font-weight: 500;
  line-height: 16px;
  color: var(--dh-ink-text);
  text-transform: none;
  letter-spacing: 0;
  background: color-mix(in srgb, var(--dh-white) 7%, transparent);
  border: 1px solid color-mix(in srgb, var(--dh-white) 16%, transparent);
  border-radius: 999px;
}

.home-hero h1 {
  margin: 10px 0 8px;
  font: var(--dh-text-display);
  color: var(--dh-white);
  letter-spacing: var(--dh-tracking-display);
}

.home-hero__desc {
  max-width: 640px;
  margin: 0;
  font-size: 13.5px;
  line-height: 22px;
  color: var(--dh-ink-text);
}

.home-hero__desc strong {
  font-weight: 600;
  color: var(--dh-white);
}

.home-hero__actions {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  margin-top: 18px;
}

.hero-btn {
  display: inline-flex;
  gap: 6px;
  align-items: center;
  height: 36px;
  padding: 0 14px;
  font: 500 13px/1 var(--dh-font-sans);
  text-decoration: none;
  cursor: pointer;
  border: 1px solid transparent;
  border-radius: 8px;
  transition: background 0.15s ease, border-color 0.15s ease, transform 0.15s ease;
}

.hero-btn:focus-visible {
  outline: 2px solid var(--dh-cobalt-300);
  outline-offset: 2px;
}

.hero-btn:active {
  transform: translateY(1px);
}

.hero-btn--primary {
  color: var(--dh-ink-900);
  background: var(--dh-white);
}

.hero-btn--primary:hover {
  background: var(--dh-cobalt-50);
}

.hero-btn--ghost {
  color: var(--dh-white);
  background: color-mix(in srgb, var(--dh-white) 8%, transparent);
  border-color: color-mix(in srgb, var(--dh-white) 22%, transparent);
}

.hero-btn--ghost:hover:not(:disabled) {
  background: color-mix(in srgb, var(--dh-white) 15%, transparent);
}

.hero-btn--ghost:disabled {
  cursor: default;
  opacity: 0.65;
}

.is-spinning {
  animation: home-spin 0.9s linear infinite;
}

.hero-visual {
  position: relative;
  z-index: 1;
  display: flex;
  flex-direction: column;
  gap: 8px;
  align-items: center;
  justify-content: center;
  min-width: 0;
}

.hero-visual__svg {
  display: block;
  width: 100%;
  max-width: 330px;
  height: auto;
}

.hv-ring {
  fill: none;
  stroke: color-mix(in srgb, var(--dh-white) 15%, transparent);
  stroke-width: 1;
  stroke-dasharray: 4 6;
}

.hv-ring--inner {
  stroke: color-mix(in srgb, var(--dh-cobalt-300) 28%, transparent);
}

.hv-ring--core {
  fill: color-mix(in srgb, var(--dh-cobalt-500) 12%, transparent);
  stroke: color-mix(in srgb, var(--dh-cobalt-300) 42%, transparent);
  stroke-dasharray: none;
}

.hv-links path {
  fill: none;
  stroke: color-mix(in srgb, var(--dh-cobalt-300) 46%, transparent);
  stroke-width: 1.2;
}

.hv-links .hv-link--soft {
  stroke: color-mix(in srgb, var(--dh-viz-2) 34%, transparent);
  stroke-dasharray: 3 5;
}

.hv-nodes circle {
  fill: var(--dh-cobalt-300);
  stroke: var(--dh-ink-900);
  stroke-width: 2;
}

.hv-nodes .hv-node--core {
  fill: var(--dh-white);
  stroke: var(--dh-cobalt-400);
  stroke-width: 3;
}

.hv-nodes .hv-node--blue {
  fill: var(--dh-viz-2);
}

.hv-bars rect {
  fill: var(--dh-cobalt-400);
  opacity: 0.85;
}

.hv-bars .hv-bar--soft {
  fill: var(--dh-viz-2);
  opacity: 0.5;
}

.hero-visual__chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  justify-content: center;
}

.hero-visual__chips span {
  padding: 2px 8px;
  font-size: 11px;
  line-height: 17px;
  color: var(--dh-white);
  white-space: nowrap;
  background: color-mix(in srgb, var(--dh-white) 9%, transparent);
  border: 1px solid color-mix(in srgb, var(--dh-white) 14%, transparent);
  border-radius: 999px;
}

/* ---------- KPI 卡片 ---------- */
.home-kpi-grid {
  display: grid;
  grid-template-columns: repeat(6, minmax(0, 1fr));
  gap: var(--dh-space-3);
}

.home-kpi {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
  padding: 15px 16px 14px;
  background: var(--dh-color-surface);
  border: 1px solid var(--dh-color-border);
  border-radius: var(--dh-radius-lg);
  box-shadow: var(--dh-shadow-1);
  transition: border-color 0.15s ease, box-shadow 0.15s ease;
}

.home-kpi:hover {
  border-color: var(--dh-color-border-strong);
  box-shadow: var(--dh-shadow-2);
}

.home-kpi--teal {
  --tone: var(--dh-viz-1);
}

.home-kpi--blue {
  --tone: var(--dh-viz-2);
}

.home-kpi--amber {
  --tone: var(--dh-viz-3);
}

.home-kpi--purple {
  --tone: var(--dh-viz-4);
}

.home-kpi--green {
  --tone: var(--dh-viz-6);
}

.home-kpi--cyan {
  --tone: var(--dh-viz-7);
}

.home-kpi__head {
  display: flex;
  gap: 8px;
  align-items: center;
  min-width: 0;
}

.home-kpi__icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 30px;
  height: 30px;
  flex-shrink: 0;
  color: var(--tone);
  background: color-mix(in srgb, var(--tone) 13%, transparent);
  border-radius: 8px;
}

.home-kpi__label {
  overflow: hidden;
  font-size: 12px;
  font-weight: 500;
  line-height: 18px;
  color: var(--dh-color-text-muted);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.home-kpi__value {
  font: var(--dh-text-kpi);
  color: var(--dh-color-text);
  font-variant-numeric: tabular-nums;
  letter-spacing: var(--dh-tracking-kpi);
}

.home-kpi__foot {
  overflow: hidden;
  font-size: 11.5px;
  line-height: 17px;
  color: var(--dh-color-text-muted);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.home-asset-warn {
  margin: 0;
}

/* ---------- 卡片通用头 ---------- */
.home-card-head {
  align-items: center;
  min-height: 0;
  margin-bottom: var(--dh-space-4);
}

.home-title-row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}

.home-subtitle {
  margin: 3px 0 0;
  font-size: 12px;
  line-height: 18px;
  color: var(--dh-color-text-muted);
}

.home-code-chip {
  padding: 1px 7px;
  font-family: var(--dh-font-mono);
  font-size: 11px;
  line-height: 17px;
  color: var(--dh-color-text-muted);
  background: var(--dh-color-surface-subtle);
  border: 1px solid var(--dh-color-border);
  border-radius: 6px;
}

.home-count-badge {
  flex-shrink: 0;
  padding: 2px 8px;
  font-size: 11.5px;
  font-weight: 500;
  line-height: 18px;
  color: var(--dh-color-text-secondary);
  background: var(--dh-color-surface-subtle);
  border: 1px solid var(--dh-color-border);
  border-radius: 999px;
}

/* ---------- 主网格：左侧趋势 + 域分布，右侧动态 + 入口，底部资产概览 ---------- */
.home-main-grid {
  display: grid;
  grid-template-columns: minmax(0, 2.05fr) minmax(300px, 1fr);
  grid-template-areas:
    'trend side'
    'domain side'
    'assets assets';
  gap: var(--dh-space-5);
  align-items: stretch;
}

.home-trend-card {
  grid-area: trend;
  min-width: 0;
}

.home-domain-card {
  grid-area: domain;
  min-width: 0;
}

.home-assets-card {
  grid-area: assets;
  min-width: 0;
}

.home-side-stack {
  display: flex;
  flex-direction: column;
  gap: var(--dh-space-5);
  min-width: 0;
  grid-area: side;
}

.home-side-stack .home-activity-card {
  flex: 1;
}

.home-activity-card,
.home-quick-card,
.home-health-card {
  min-width: 0;
}

.home-trend-card :deep(.dh-banner) {
  margin-bottom: var(--dh-space-3);
}

.home-segment {
  display: inline-flex;
  padding: 2px;
  background: var(--dh-color-surface-subtle);
  border: 1px solid var(--dh-color-border);
  border-radius: 8px;
}

.home-segment__btn {
  height: 28px;
  padding: 0 10px;
  font: 500 12px/1 var(--dh-font-sans);
  color: var(--dh-color-text-muted);
  cursor: pointer;
  background: transparent;
  border: 0;
  border-radius: 6px;
  transition: background 0.15s ease, color 0.15s ease;
}

.home-segment__btn:hover:not(:disabled):not(.is-active) {
  color: var(--dh-color-text);
}

.home-segment__btn.is-active {
  color: var(--dh-color-text);
  background: var(--dh-color-surface);
  box-shadow: var(--dh-shadow-1);
}

.home-segment__btn:disabled {
  cursor: default;
  opacity: 0.6;
}

.home-segment__btn:focus-visible {
  outline: 2px solid var(--dh-color-focus);
  outline-offset: 1px;
}

.home-trend-summary {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  margin-bottom: var(--dh-space-3);
}

.home-trend-stat {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 7px 11px;
  background: var(--dh-color-surface-subtle);
  border: 1px solid var(--dh-color-border);
  border-radius: 9px;
}

.home-trend-stat span {
  font-size: 11px;
  line-height: 16px;
  color: var(--dh-color-text-muted);
}

.home-trend-stat strong {
  font-size: 15px;
  font-weight: 600;
  line-height: 22px;
  color: var(--dh-color-text);
  font-variant-numeric: tabular-nums;
}

.home-trend-stat small {
  margin-left: 3px;
  font-size: 11px;
  font-weight: 400;
  color: var(--dh-color-text-muted);
}

.home-trend-pill {
  margin-left: auto;
  padding: 3px 9px;
  font-size: 11.5px;
  font-weight: 600;
  line-height: 18px;
  white-space: nowrap;
  border-radius: 999px;
}

.home-trend-pill.is-up {
  color: var(--dh-color-success);
  background: var(--dh-color-success-bg);
}

.home-trend-pill.is-down {
  color: var(--dh-color-danger);
  background: var(--dh-color-danger-bg);
}

.home-trend-pill.is-flat {
  color: var(--dh-color-text-muted);
  background: var(--dh-color-neutral-bg);
}

.home-trend-chart {
  padding: 12px 14px 6px;
  background: var(--dh-color-surface-subtle);
  border: 1px solid var(--dh-color-border);
  border-radius: var(--dh-radius-md);
  transition: opacity 0.15s ease;
}

.home-trend-chart.is-loading {
  opacity: 0.55;
}

.home-details {
  margin-top: 10px;
}

.home-details summary {
  padding: 4px 0;
  font-size: 12px;
  line-height: 18px;
  color: var(--dh-color-text-muted);
  cursor: pointer;
  user-select: none;
}

.home-details summary:hover {
  color: var(--dh-color-brand);
}

.home-details :deep(.dh-table-scroll) {
  margin-top: 8px;
}

/* ---------- 最近更新 ---------- */
.home-activity-list {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 0;
  margin: 0;
  list-style: none;
}

.home-activity-item {
  display: flex;
  gap: 10px;
  align-items: flex-start;
  padding: 8px 6px;
  color: inherit;
  text-decoration: none;
  border-radius: 8px;
  transition: background 0.15s ease;
}

.home-activity-item:hover {
  background: var(--dh-color-surface-hover);
}

.home-activity-item:focus-visible {
  outline: 2px solid var(--dh-color-focus);
  outline-offset: -2px;
}

.home-activity-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 28px;
  height: 28px;
  flex-shrink: 0;
  background: color-mix(in srgb, currentColor 12%, transparent);
  border-radius: 8px;
}

.home-activity-body {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 1px;
  min-width: 0;
}

.home-activity-body strong {
  overflow: hidden;
  font-size: 13px;
  font-weight: 500;
  line-height: 20px;
  color: var(--dh-color-text);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.home-activity-body small {
  overflow: hidden;
  font-size: 11.5px;
  line-height: 17px;
  color: var(--dh-color-text-muted);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.home-activity-time {
  flex-shrink: 0;
  padding-top: 3px;
  font-size: 11px;
  line-height: 16px;
  color: var(--dh-color-text-placeholder);
  white-space: nowrap;
}

/* ---------- 常用入口 ---------- */
.home-quick-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.home-quick-item {
  display: flex;
  gap: 8px;
  align-items: center;
  min-width: 0;
  padding: 9px 9px;
  color: inherit;
  text-decoration: none;
  background: var(--dh-color-surface-subtle);
  border: 1px solid var(--dh-color-border);
  border-radius: 10px;
  transition: background 0.15s ease, border-color 0.15s ease;
}

.home-quick-item:hover {
  background: var(--dh-color-surface-hover);
  border-color: var(--dh-color-brand-border);
}

.home-quick-item:focus-visible {
  outline: 2px solid var(--dh-color-focus);
  outline-offset: 1px;
}

.home-quick-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 30px;
  height: 30px;
  flex-shrink: 0;
  background: color-mix(in srgb, currentColor 12%, transparent);
  border-radius: 8px;
}

.home-quick-body {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 1px;
  min-width: 0;
}

.home-quick-body strong {
  overflow: hidden;
  font-size: 12.5px;
  font-weight: 600;
  line-height: 18px;
  color: var(--dh-color-text);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.home-quick-body small {
  overflow: hidden;
  font-size: 10.5px;
  line-height: 15px;
  color: var(--dh-color-text-muted);
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* ---------- 指标域分布 ---------- */
.home-domain-chart {
  position: relative;
  display: flex;
  gap: 8px;
  align-items: flex-start;
  padding: 24px 2px 0;
}

.home-domain-grid {
  position: absolute;
  top: 24px;
  right: 2px;
  left: 2px;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  height: 150px;
  pointer-events: none;
}

.home-domain-grid span {
  border-top: 1px dashed var(--dh-color-border);
}

.home-domain-col {
  position: relative;
  z-index: 1;
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 7px;
  align-items: center;
  min-width: 0;
}

.home-domain-plot {
  display: flex;
  align-items: flex-end;
  justify-content: center;
  width: 100%;
  height: 150px;
}

.home-domain-bar-wrap {
  position: relative;
  display: flex;
  justify-content: center;
  width: 100%;
  max-width: 48px;
}

.home-domain-count {
  position: absolute;
  bottom: calc(100% + 4px);
  left: 50%;
  font-size: 12px;
  font-weight: 600;
  line-height: 16px;
  color: var(--dh-color-text-secondary);
  font-variant-numeric: tabular-nums;
  transform: translateX(-50%);
}

.home-domain-bar {
  width: 100%;
  height: 100%;
  border-radius: 7px 7px 3px 3px;
  opacity: 0.9;
  transition: opacity 0.15s ease, filter 0.15s ease;
}

.home-domain-col:hover .home-domain-bar {
  opacity: 1;
  filter: brightness(1.06);
}

.home-domain-label {
  max-width: 100%;
  overflow: hidden;
  font-size: 11.5px;
  line-height: 17px;
  color: var(--dh-color-text-secondary);
  text-align: center;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.home-domain-foot {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 14px;
  justify-content: space-between;
  padding-top: 10px;
  margin-top: 12px;
  font-size: 12px;
  line-height: 18px;
  color: var(--dh-color-text-muted);
  border-top: 1px solid var(--dh-color-border);
}

.home-domain-foot span {
  display: inline-flex;
  gap: 6px;
  align-items: center;
}

.home-dot {
  display: inline-block;
  width: 7px;
  height: 7px;
  border-radius: 50%;
}

.home-dot--ok {
  background: var(--dh-color-success-solid);
}

/* ---------- 资产概览表 ---------- */
.home-asset-table {
  width: 100%;
  min-width: 580px;
}

.home-asset-table th,
.home-asset-table td {
  padding: 10px 8px;
  vertical-align: middle;
}

.home-asset-name {
  display: inline-flex;
  gap: 8px;
  align-items: center;
  white-space: nowrap;
}

.home-asset-name strong {
  font-size: 13px;
  font-weight: 500;
  color: var(--dh-color-text);
}

.home-asset-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 26px;
  height: 26px;
  flex-shrink: 0;
  background: color-mix(in srgb, currentColor 12%, transparent);
  border-radius: 7px;
}

.home-progress {
  display: flex;
  gap: 8px;
  align-items: center;
  min-width: 100px;
}

.home-progress__track {
  flex: 1;
  height: 6px;
  overflow: hidden;
  background: var(--dh-color-surface-disabled);
  border-radius: 999px;
}

.home-progress__bar {
  display: block;
  height: 100%;
  border-radius: 999px;
  transition: width 0.25s ease;
}

.home-progress__bar.is-ok {
  background: var(--dh-color-success-solid);
}

.home-progress__bar.is-warn {
  background: var(--dh-color-warning-solid);
}

.home-progress__bar.is-muted {
  background: var(--dh-color-neutral-solid);
}

.home-progress__text {
  width: 34px;
  font-size: 11px;
  line-height: 16px;
  color: var(--dh-color-text-muted);
  text-align: right;
  font-variant-numeric: tabular-nums;
}

.home-col-note {
  min-width: 132px;
}

.home-col-link {
  width: 30px;
  text-align: right;
}

.home-asset-link {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 26px;
  height: 26px;
  color: var(--dh-color-text-muted);
  border-radius: 7px;
  transition: background 0.15s ease, color 0.15s ease;
}

.home-asset-link:hover {
  color: var(--dh-color-brand);
  background: var(--dh-color-brand-soft);
}

.home-asset-link:focus-visible {
  outline: 2px solid var(--dh-color-focus);
  outline-offset: 1px;
}

.home-visually-hidden {
  position: absolute;
  width: 1px;
  height: 1px;
  padding: 0;
  margin: -1px;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
  white-space: nowrap;
  border: 0;
}

/* ---------- 部署自检 ---------- */
.home-health-pill {
  display: inline-flex;
  gap: 6px;
  align-items: center;
  padding: 3px 9px;
  font-size: 12px;
  font-weight: 500;
  line-height: 18px;
  border-radius: 999px;
}

.home-health-pill i {
  display: inline-block;
  width: 7px;
  height: 7px;
  border-radius: 50%;
}

.home-health-pill.is-ok {
  color: var(--dh-color-success);
  background: var(--dh-color-success-bg);
}

.home-health-pill.is-ok i {
  background: var(--dh-color-success-solid);
}

.home-health-pill.is-warn {
  color: var(--dh-color-danger);
  background: var(--dh-color-danger-bg);
}

.home-health-pill.is-warn i {
  background: var(--dh-color-danger-solid);
}

.home-check-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(320px, 1fr));
  gap: 8px;
}

.home-check {
  display: flex;
  gap: 8px;
  align-items: flex-start;
  min-width: 0;
  padding: 8px 10px;
  background: var(--dh-color-surface-subtle);
  border: 1px solid var(--dh-color-border);
  border-left-width: 3px;
  border-radius: 8px;
}

.home-check.is-ok {
  border-left-color: var(--dh-color-success-solid);
}

.home-check.is-fail {
  background: var(--dh-color-danger-bg);
  border-left-color: var(--dh-color-danger-solid);
}

.home-check__icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 20px;
  height: 20px;
  flex-shrink: 0;
  margin-top: 1px;
  border-radius: 50%;
}

.home-check.is-ok .home-check__icon {
  color: var(--dh-color-success);
  background: var(--dh-color-success-bg);
}

.home-check.is-fail .home-check__icon {
  color: var(--dh-color-danger);
  background: var(--dh-color-danger-bg);
}

.home-check__body {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 1px;
  min-width: 0;
}

.home-check__body strong {
  font-family: var(--dh-font-mono);
  font-size: 12px;
  font-weight: 600;
  line-height: 18px;
  color: var(--dh-color-text);
}

.home-check__body span {
  display: -webkit-box;
  overflow: hidden;
  font-size: 11.5px;
  line-height: 17px;
  color: var(--dh-color-text-muted);
  word-break: break-word;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
}

@keyframes home-pulse {
  0% {
    opacity: 0.5;
    transform: scale(0.8);
  }
  100% {
    opacity: 0;
    transform: scale(1.7);
  }
}

@keyframes home-spin {
  to {
    transform: rotate(360deg);
  }
}

@media (max-width: 1180px) {
  .home-kpi-grid {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }

  .home-main-grid {
    grid-template-columns: minmax(0, 1fr);
    grid-template-areas:
      'trend'
      'side'
      'domain'
      'assets';
  }
}

@media (max-width: 900px) {
  .home-hero {
    grid-template-columns: minmax(0, 1fr);
    padding: 24px 22px;
  }

  .hero-visual {
    display: none;
  }
}

@media (max-width: 640px) {
  .home-kpi-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .home-hero h1 {
    font-size: 24px;
    line-height: 32px;
  }

  .home-trend-pill {
    margin-left: 0;
  }

  .home-col-note {
    display: none;
  }

  .home-check-grid {
    grid-template-columns: minmax(0, 1fr);
  }

  .home-quick-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>