<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'

import { ApiFailure } from '@/api/http'
import {
  createSyncJob,
  deleteSyncJob,
  getSource,
  listCdcStreams,
  listConnectors,
  listSyncRuns,
  resetCdcCheckpoint,
  updateSyncJob,
  type CdcStreamItem,
  type CdcSummary,
  type ConnectorInfo,
  type JobCreatePayload,
  type JobItem,
  type RunItem,
  type SourceDetail
} from '@/api/sources'
import DhButton from '@/components/ui/DhButton.vue'
import DhCode from '@/components/ui/DhCode.vue'
import DhConfirm from '@/components/ui/DhConfirm.vue'
import DhDrawer from '@/components/ui/DhDrawer.vue'
import DhDropdown from '@/components/ui/DhDropdown.vue'
import DhEmpty from '@/components/ui/DhEmpty.vue'
import DhField from '@/components/ui/DhField.vue'
import DhIcon from '@/components/ui/DhIcon.vue'
import DhIconButton from '@/components/ui/DhIconButton.vue'
import DhInput from '@/components/ui/DhInput.vue'
import DhSelect from '@/components/ui/DhSelect.vue'
import DhSkeleton from '@/components/ui/DhSkeleton.vue'
import DhStatusBadge from '@/components/ui/DhStatusBadge.vue'
import DhSwitch from '@/components/ui/DhSwitch.vue'
import DhTable from '@/components/ui/DhTable.vue'
import DhTabs from '@/components/ui/DhTabs.vue'
import DhTextarea from '@/components/ui/DhTextarea.vue'
import type { BadgeTone, DropdownItem, TabItem } from '@/components/ui/types'
import { notify } from '@/stores/notify'
import { useUserStore } from '@/stores/user'

type TabKey = 'overview' | 'jobs' | 'cdc' | 'runs'
type ConfirmAction = 'reset' | 'cdc' | 'delete' | null

const VALID_TABS: TabKey[] = ['overview', 'jobs', 'cdc', 'runs']
const MODE_LABELS: Record<string, string> = {
  full: '全量 full',
  incremental: '增量 incremental',
  cdc: '实时 CDC cdc'
}

const route = useRoute()
const router = useRouter()
const user = useUserStore()
const sourceKey = String(route.params.key ?? '')
const canWrite = computed(() => user.has('datahub:source:write'))

/* ---------- 基础数据 ---------- */
const detail = ref<SourceDetail | null>(null)
const connectors = ref<ConnectorInfo[]>([])
const loading = ref(true)
const errorMessage = ref('')
const activeJob = ref('')
const runs = ref<RunItem[]>([])
const runsLoading = ref(false)
const runsError = ref('')

/* ---------- 标签页（与 ?tab= 同步） ---------- */
function tabFromQuery(): TabKey {
  const raw = Array.isArray(route.query.tab) ? route.query.tab[0] : route.query.tab
  return VALID_TABS.includes(raw as TabKey) ? (raw as TabKey) : 'overview'
}

const activeTab = ref<TabKey>(tabFromQuery())
const tabModel = computed({
  get: () => activeTab.value,
  set: (value: string) => {
    const next = (VALID_TABS.includes(value as TabKey) ? value : 'overview') as TabKey
    activeTab.value = next
    void router.replace({ query: { ...route.query, tab: next } })
  }
})
watch(
  () => route.query.tab,
  () => {
    const next = tabFromQuery()
    if (next !== activeTab.value) activeTab.value = next
  }
)

/* ---------- 实时 CDC 监控 ---------- */
const cdcStreams = ref<CdcStreamItem[]>([])
const cdcSummary = ref<CdcSummary | null>(null)
const cdcLoading = ref(false)
const cdcError = ref('')
const cdcBusyKey = ref('')
const cdcPaused = ref(false)
const expandedCdc = ref('')
let cdcTimer: number | undefined

/* ---------- 运行历史 ---------- */
const jobs = computed<JobItem[]>(() => detail.value?.jobs ?? [])
const connections = computed(() => detail.value?.connections ?? [])
const jobOptions = computed(() =>
  jobs.value.map((job) => ({ label: `${job.key} · ${job.name}`, value: job.key }))
)

/* ---------- 新建同步任务抽屉 ---------- */
const drawerOpen = ref(false)
const creatingJob = ref(false)
const jobFormError = ref('')
const fieldErrors = reactive({ key: '', sourceTable: '', fieldMapping: '' })
const jobForm = reactive({
  key: '',
  name: '',
  mode: 'full' as JobCreatePayload['mode'],
  connection_name: 'default',
  source_table: '',
  target_schema: 'ods',
  target_table: '',
  batch_size: 5000,
  schedule_cron: '0 2 * * *',
  enabled: true,
  field_mapping_text: ''
})

/* ---------- 二次确认 ---------- */
const confirmState = reactive({
  open: false,
  title: '',
  message: '',
  confirmText: '确认',
  danger: false,
  loading: false,
  action: null as ConfirmAction,
  targetKey: ''
})

const supportedModes = computed<string[]>(() => {
  const type = detail.value?.source_type ?? ''
  const info = connectors.value.find((c) => c.type_key === type)
  return info?.supported_modes?.length ? info.supported_modes : ['full', 'incremental', 'cdc']
})

const modeOptions = computed(() =>
  supportedModes.value.map((mode) => ({ label: MODE_LABELS[mode] ?? mode, value: mode }))
)
const schemaOptions = ['ods', 'dwd', 'dws', 'ads'].map((schema) => ({ label: schema, value: schema }))
const connectionOptions = computed(() => {
  const names = connections.value.map((conn) => conn.name)
  if (!names.length) return [{ label: 'default', value: 'default' }]
  return names.map((name) => ({ label: name, value: name }))
})

const tabs = computed<TabItem[]>(() => [
  { key: 'overview', label: '概览' },
  { key: 'jobs', label: '同步任务', count: jobs.value.length },
  { key: 'cdc', label: '实时 CDC', count: cdcStreams.value.length },
  { key: 'runs', label: '运行历史', count: runs.value.length }
])

const cdcStats = computed(() => {
  const summary = cdcSummary.value
  if (summary) {
    return [
      { label: '任务', value: summary.total },
      { label: '运行中', value: summary.running },
      { label: '重连中', value: summary.reconnecting },
      { label: '健康', value: summary.healthy }
    ]
  }
  const list = cdcStreams.value
  return [
    { label: '任务', value: list.length },
    { label: '运行中', value: list.filter((item) => cdcStatusText(item) === 'running').length },
    {
      label: '重连中',
      value: list.filter((item) => cdcStatusText(item) === 'reconnecting').length
    },
    { label: '健康', value: list.filter((item) => item.state.healthy).length }
  ]
})

watch(
  () => supportedModes.value.join(','),
  () => {
    if (!supportedModes.value.includes(jobForm.mode)) {
      jobForm.mode = (supportedModes.value[0] ?? 'full') as JobCreatePayload['mode']
    }
  }
)

watch(
  () => jobForm.key,
  () => {
    fieldErrors.key = ''
    jobFormError.value = ''
  }
)
watch(
  () => jobForm.source_table,
  () => {
    fieldErrors.sourceTable = ''
    jobFormError.value = ''
  }
)
watch(
  () => jobForm.field_mapping_text,
  () => {
    fieldErrors.fieldMapping = ''
    jobFormError.value = ''
  }
)

async function load(): Promise<void> {
  errorMessage.value = ''
  try {
    const data = await getSource(sourceKey)
    detail.value = data
    const keys = data.jobs.map((job) => job.key)
    if (keys.length) {
      if (!keys.includes(activeJob.value)) await selectJob(keys[0]!)
    } else {
      activeJob.value = ''
      runs.value = []
    }
  } catch (error) {
    errorMessage.value = error instanceof ApiFailure ? error.message : '加载数据源失败'
  }
}

async function refreshAll(): Promise<void> {
  loading.value = true
  try {
    await Promise.all([load(), loadConnectors(), loadCdc(true)])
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

async function selectJob(key: string): Promise<void> {
  activeJob.value = key
  runsLoading.value = true
  runsError.value = ''
  try {
    runs.value = (await listSyncRuns(key, 1, 10)).items
  } catch (error) {
    runs.value = []
    runsError.value = error instanceof ApiFailure ? error.message : '加载运行历史失败'
  } finally {
    runsLoading.value = false
  }
}

async function loadCdc(manual = false): Promise<void> {
  if (manual || !cdcStreams.value.length) cdcLoading.value = true
  try {
    const result = await listCdcStreams({ source_key: sourceKey })
    cdcStreams.value = result.items
    cdcSummary.value = result.summary
    cdcError.value = ''
  } catch (error) {
    cdcError.value = error instanceof ApiFailure ? error.message : '加载 CDC 状态失败'
  } finally {
    cdcLoading.value = false
  }
}

function cdcStatusText(item: CdcStreamItem): string {
  if (!item.enabled && item.state.status !== 'running') return 'stopped'
  return item.state.status
}

function cdcStatusLabel(status: string): string {
  const labels: Record<string, string> = {
    running: '运行中',
    reconnecting: '重连中',
    stopped: '已停止',
    pending: '待启动',
    error: '异常'
  }
  return labels[status] ?? status
}

function cdcTone(item: CdcStreamItem): BadgeTone {
  const status = cdcStatusText(item)
  if (status === 'error') return 'danger'
  if (status === 'reconnecting' || status === 'pending') return 'warn'
  if (status === 'running') return item.state.healthy ? 'ok' : 'warn'
  return 'neutral'
}

function heartbeatText(item: CdcStreamItem): string {
  const age = item.state.heartbeat_age_seconds
  return age === null ? '暂无心跳' : `心跳 ${age}s 前`
}

function checkpointText(value: Record<string, unknown>): string {
  if (!value || !Object.keys(value).length) return '—'
  const text = JSON.stringify(value)
  return text.length > 28 ? `${text.slice(0, 25)}…` : text
}

function checkpointJson(item: CdcStreamItem): string {
  if (!item.state.has_checkpoint || !item.state.checkpoint) return '—'
  return JSON.stringify(item.state.checkpoint, null, 2)
}

function modeTone(mode: string): BadgeTone {
  if (mode === 'cdc') return 'cdc'
  if (mode === 'incremental') return 'info'
  return 'neutral'
}

function runTone(status: string): BadgeTone {
  const value = status.toLowerCase()
  if (['success', 'succeeded', 'ok'].includes(value)) return 'ok'
  if (['failed', 'error'].includes(value)) return 'danger'
  if (['running', 'started'].includes(value)) return 'info'
  if (['retry', 'retrying'].includes(value)) return 'warn'
  return 'neutral'
}

function formatDuration(run: RunItem): string {
  if (!run.started_at || !run.finished_at) return '—'
  const ms = new Date(run.finished_at).getTime() - new Date(run.started_at).getTime()
  if (!Number.isFinite(ms) || ms < 0) return '—'
  if (ms < 1000) return `${ms}ms`
  if (ms < 60000) return `${(ms / 1000).toFixed(1)}s`
  const minutes = Math.floor(ms / 60000)
  const seconds = Math.round((ms % 60000) / 1000)
  return `${minutes}m ${seconds}s`
}

function toggleExpand(key: string): void {
  expandedCdc.value = expandedCdc.value === key ? '' : key
}

function toggleCdcPause(): void {
  cdcPaused.value = !cdcPaused.value
  if (!cdcPaused.value) void loadCdc(false)
}

async function toggleCdc(item: CdcStreamItem): Promise<void> {
  if (!canWrite.value || cdcBusyKey.value) return
  cdcBusyKey.value = item.job_key
  try {
    await updateSyncJob(item.job_key, { enabled: !item.enabled })
    notify('success', `${item.job_key} 已${item.enabled ? '停用' : '启用'}`)
    await Promise.all([loadCdc(false), load()])
  } catch (error) {
    if (error instanceof ApiFailure) notify('error', error.message, error.traceId)
    else notify('error', '切换 CDC 任务状态失败')
  } finally {
    cdcBusyKey.value = ''
  }
}

function askResetCheckpoint(item: CdcStreamItem): void {
  if (!canWrite.value || cdcBusyKey.value) return
  Object.assign(confirmState, {
    open: true,
    title: '重置 CDC 断点',
    message: `确认清空 ${item.job_key} 的 CDC 断点并重置状态？下次启动将从当前时间点重新监听。`,
    confirmText: '重置断点',
    danger: true,
    loading: false,
    action: 'reset' as ConfirmAction,
    targetKey: item.job_key
  })
}

function askSwitchToCdc(job: JobItem): void {
  if (!canWrite.value) return
  Object.assign(confirmState, {
    open: true,
    title: '转为实时 CDC',
    message: `将任务 ${job.key} 切换为实时 CDC（mode=cdc）？任务会先停用，确认源库 binlog/WAL 就绪后再启用。`,
    confirmText: '转为 CDC',
    danger: false,
    loading: false,
    action: 'cdc' as ConfirmAction,
    targetKey: job.key
  })
}

function askDeleteJob(job: JobItem): void {
  if (!canWrite.value) return
  Object.assign(confirmState, {
    open: true,
    title: '删除同步任务',
    message: `确认删除同步任务 ${job.key}？（软删除，历史运行记录保留）`,
    confirmText: '删除',
    danger: true,
    loading: false,
    action: 'delete' as ConfirmAction,
    targetKey: job.key
  })
}

async function runConfirm(): Promise<void> {
  if (!confirmState.action || confirmState.loading) return
  const { action, targetKey } = confirmState
  confirmState.loading = true
  try {
    if (action === 'reset') {
      cdcBusyKey.value = targetKey
      await resetCdcCheckpoint(targetKey)
      notify('success', `${targetKey} 断点已重置`)
      await loadCdc(false)
    } else if (action === 'cdc') {
      await updateSyncJob(targetKey, { mode: 'cdc', enabled: false })
      notify('success', `${targetKey} 已切换为实时 CDC（请配置源库 binlog/WAL 后启用）`)
      await Promise.all([load(), loadCdc(false)])
    } else if (action === 'delete') {
      await deleteSyncJob(targetKey)
      notify('success', `${targetKey} 已删除`)
      if (activeJob.value === targetKey) activeJob.value = ''
      await Promise.all([load(), loadCdc(false)])
    }
  } catch (error) {
    if (error instanceof ApiFailure) notify('error', error.message, error.traceId)
    else notify('error', '操作失败，请稍后重试')
  } finally {
    confirmState.loading = false
    confirmState.open = false
    confirmState.action = null
    cdcBusyKey.value = ''
  }
}

function jobMenuItems(job: JobItem): DropdownItem[] {
  const items: DropdownItem[] = []
  if (canWrite.value && job.mode !== 'cdc' && supportedModes.value.includes('cdc')) {
    items.push({ key: 'cdc', label: '转为 CDC', icon: 'zap' })
  }
  if (canWrite.value) {
    items.push({
      key: 'delete',
      label: '删除',
      icon: 'trash',
      danger: true,
      separatorBefore: items.length > 0
    })
  }
  return items
}

function onJobMenu(job: JobItem, key: string): void {
  if (key === 'cdc') askSwitchToCdc(job)
  else if (key === 'delete') askDeleteJob(job)
}

function onJobRowClick(job: JobItem): void {
  void selectJob(job.key)
  tabModel.value = 'runs'
}

function defaultTargetTable(): string {
  const prefix = jobForm.mode === 'cdc' ? 'ods_cdc_' : 'ods_'
  const base = detail.value?.key ?? 'source'
  const table = jobForm.source_table.trim().replace(/[^A-Za-z0-9_]/g, '_') || 'table'
  return `${prefix}${base}_${table}`.toLowerCase()
}

function onSourceTableInput(value: string): void {
  jobForm.source_table = value
  if (!jobForm.target_table || jobForm.target_table.startsWith('ods_')) {
    jobForm.target_table = defaultTargetTable()
  }
}

function resetJobForm(presetMode?: string): void {
  const modes = supportedModes.value
  const mode = (
    presetMode && modes.includes(presetMode)
      ? presetMode
      : modes.includes('full')
        ? 'full'
        : (modes[0] ?? 'full')
  ) as JobCreatePayload['mode']
  jobForm.key = ''
  jobForm.name = ''
  jobForm.mode = mode
  jobForm.connection_name = connections.value[0]?.name ?? 'default'
  jobForm.source_table = ''
  jobForm.target_schema = 'ods'
  jobForm.target_table = ''
  jobForm.batch_size = 5000
  jobForm.schedule_cron = '0 2 * * *'
  jobForm.enabled = true
  jobForm.field_mapping_text = ''
  jobFormError.value = ''
  fieldErrors.key = ''
  fieldErrors.sourceTable = ''
  fieldErrors.fieldMapping = ''
}

function openCreateDrawer(presetMode?: string): void {
  if (!canWrite.value) return
  resetJobForm(presetMode)
  drawerOpen.value = true
}

function closeDrawer(): void {
  if (creatingJob.value) return
  drawerOpen.value = false
}

async function submitJob(): Promise<void> {
  if (!canWrite.value || creatingJob.value) return
  fieldErrors.key = ''
  fieldErrors.sourceTable = ''
  fieldErrors.fieldMapping = ''
  jobFormError.value = ''
  const key = jobForm.key.trim()
  const name = jobForm.name.trim() || key
  const sourceTable = jobForm.source_table.trim()
  const targetTable = jobForm.target_table.trim() || defaultTargetTable()
  if (!/^[a-z][a-z0-9_]{1,62}$/.test(key)) {
    fieldErrors.key = '任务 key 须以小写字母开头，仅含小写字母/数字/下划线，长度 2-63'
    jobFormError.value = fieldErrors.key
    return
  }
  if (!sourceTable) {
    fieldErrors.sourceTable = '请填写源表（CDC 模式下为源表名 / Kafka topic）'
    jobFormError.value = fieldErrors.sourceTable
    return
  }
  let fieldMapping: Record<string, string> | undefined
  if (jobForm.field_mapping_text.trim()) {
    try {
      const parsed = JSON.parse(jobForm.field_mapping_text)
      if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
        fieldMapping = parsed as Record<string, string>
      } else {
        throw new Error('not object')
      }
    } catch {
      fieldErrors.fieldMapping = '字段映射需为 JSON 对象，如 {"src_col": "dst_col"}'
      jobFormError.value = fieldErrors.fieldMapping
      return
    }
  }
  creatingJob.value = true
  try {
    const payload: JobCreatePayload = {
      key,
      source_key: sourceKey,
      connection_name: jobForm.connection_name.trim() || 'default',
      name,
      mode: jobForm.mode,
      source_table: sourceTable,
      target_schema: jobForm.target_schema.trim() || 'ods',
      target_table: targetTable,
      batch_size: Number(jobForm.batch_size) || 5000,
      schedule_cron: jobForm.schedule_cron.trim() || '0 2 * * *',
      enabled: jobForm.enabled,
      field_mapping: fieldMapping
    }
    await createSyncJob(payload)
    notify(
      'success',
      `同步任务 ${key} 已创建${jobForm.mode === 'cdc' ? '（CDC 任务由 datahub-cdc-listener 常驻消费）' : ''}`
    )
    resetJobForm()
    drawerOpen.value = false
    await Promise.all([load(), loadCdc(false)])
  } catch (error) {
    if (error instanceof ApiFailure) {
      jobFormError.value = `${error.message}${error.error ? `（${error.error}）` : ''}`
    } else {
      jobFormError.value = '创建同步任务失败'
    }
  } finally {
    creatingJob.value = false
  }
}

onMounted(async () => {
  await Promise.all([load(), loadConnectors(), loadCdc(false)])
  loading.value = false
  cdcTimer = window.setInterval(() => {
    if (!cdcPaused.value && document.visibilityState === 'visible') void loadCdc(false)
  }, 3000)
})

onBeforeUnmount(() => {
  if (cdcTimer) window.clearInterval(cdcTimer)
})
</script>

<template>
  <section class="page">
    <!-- 数据源头 -->
    <div class="dh-source-head">
      <div class="dh-source-head__main">
        <RouterLink to="/source" class="dh-back-link">
          <DhIcon name="arrow-left" :size="14" />
          数据源
        </RouterLink>
        <div class="dh-source-head__title">
          <h1>{{ detail?.name ?? sourceKey }}</h1>
          <DhCode>{{ detail?.key ?? sourceKey }}</DhCode>
          <span v-if="detail" class="badge">{{ detail.source_type }}</span>
          <DhStatusBadge v-if="detail" :tone="detail.status === 'active' ? 'ok' : 'warn'" dot>
            {{ detail.status }}
          </DhStatusBadge>
        </div>
        <p v-if="detail?.description" class="dh-source-head__desc">{{ detail.description }}</p>
      </div>
      <div class="card-actions">
        <DhButton icon="refresh" :loading="loading" @click="refreshAll">刷新</DhButton>
      </div>
    </div>

    <DhTabs v-model="tabModel" :tabs="tabs" aria-label="数据源详情" id-prefix="source" />

    <!-- 加载失败 -->
    <div v-if="errorMessage && !detail" class="card">
      <DhEmpty title="加载数据源失败" :description="errorMessage">
        <DhButton icon="rotate-ccw" @click="refreshAll">重试</DhButton>
      </DhEmpty>
    </div>

    <!-- 首次加载骨架 -->
    <div v-else-if="loading && !detail" class="dh-panel dh-detail-skeleton">
      <DhSkeleton variant="card" :delay="0" />
      <DhSkeleton variant="table" :rows="5" :delay="0" />
    </div>

    <template v-else>
      <!-- 概览 -->
      <div
        v-if="activeTab === 'overview'"
        id="source-panel-overview"
        class="dh-panel dh-split"
        role="tabpanel"
        aria-labelledby="source-tab-overview"
      >
        <div class="card">
          <div class="card-head">
            <h2>基本信息</h2>
          </div>
          <dl v-if="detail" class="dh-def">
            <dt>Key</dt>
            <dd><DhCode>{{ detail.key }}</DhCode></dd>
            <dt>名称</dt>
            <dd>{{ detail.name }}</dd>
            <dt>类型</dt>
            <dd><span class="badge">{{ detail.source_type }}</span></dd>
            <dt>业务域</dt>
            <dd>{{ detail.biz_domain || '—' }}</dd>
            <dt>状态</dt>
            <dd>
              <DhStatusBadge :tone="detail.status === 'active' ? 'ok' : 'warn'" dot>
                {{ detail.status }}
              </DhStatusBadge>
            </dd>
            <dt>说明</dt>
            <dd>{{ detail.description || '—' }}</dd>
            <dt>创建时间</dt>
            <dd>{{ detail.created_at ?? '—' }}</dd>
            <dt>更新时间</dt>
            <dd>{{ detail.updated_at ?? '—' }}</dd>
          </dl>
        </div>

        <div class="card">
          <div class="card-head">
            <h2>连接</h2>
            <span class="muted small">{{ connections.length }} 个连接</span>
          </div>
          <DhTable label="连接列表">
            <table class="table dh-table-wide">
              <thead>
                <tr>
                  <th scope="col">名称</th>
                  <th scope="col">角色</th>
                  <th scope="col">状态</th>
                  <th scope="col">凭据</th>
                  <th scope="col">最近测试</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="conn in connections" :key="conn.name">
                  <td>{{ conn.name }}</td>
                  <td>{{ conn.conn_role }}</td>
                  <td>
                    <DhStatusBadge :tone="conn.status === 'active' ? 'ok' : 'neutral'" dot>
                      {{ conn.status }}
                    </DhStatusBadge>
                  </td>
                  <td>{{ conn.has_secret ? '已配置（加密存储）' : '未配置' }}</td>
                  <td class="muted">{{ conn.last_tested_at ?? '—' }}</td>
                </tr>
                <tr v-if="!connections.length">
                  <td colspan="5">
                    <DhEmpty title="暂无连接" description="该数据源尚未配置连接信息。" />
                  </td>
                </tr>
              </tbody>
            </table>
          </DhTable>
        </div>
      </div>

      <!-- 同步任务 -->
      <div
        v-else-if="activeTab === 'jobs'"
        id="source-panel-jobs"
        class="dh-panel"
        role="tabpanel"
        aria-labelledby="source-tab-jobs"
      >
        <div class="card">
          <div class="card-head">
            <div class="dh-card__titles">
              <h2>同步任务</h2>
              <p class="dh-card__desc">支持 full / incremental / cdc 三种模式；点击任务行查看运行历史。</p>
            </div>
            <div class="card-actions">
              <DhButton
                v-if="canWrite"
                variant="primary"
                icon="plus"
                @click="openCreateDrawer('full')"
              >
                新建同步任务
              </DhButton>
            </div>
          </div>

          <DhTable label="同步任务列表">
            <table class="table dh-table-wide">
              <thead>
                <tr>
                  <th scope="col">任务</th>
                  <th scope="col">模式</th>
                  <th scope="col">源 → 目标</th>
                  <th scope="col">调度</th>
                  <th scope="col">状态</th>
                  <th scope="col">最近运行</th>
                  <th scope="col">操作</th>
                </tr>
              </thead>
              <tbody>
                <template v-for="job in jobs" :key="job.key">
                  <tr
                    class="dh-row-click"
                    :class="{ 'row-active': job.key === activeJob }"
                    @click="onJobRowClick(job)"
                  >
                    <td>
                      <div class="dh-mono-strong">{{ job.key }}</div>
                      <div class="muted small">{{ job.name }}</div>
                    </td>
                    <td><DhStatusBadge :tone="modeTone(job.mode)">{{ job.mode }}</DhStatusBadge></td>
                    <td>
                      <div class="dh-mono-small">{{ job.source_table }}</div>
                      <div class="muted small">
                        → {{ job.target_schema }}.{{ job.target_table }}
                      </div>
                    </td>
                    <td>
                      <DhCode v-if="job.mode !== 'cdc'">{{ job.schedule_cron }}</DhCode>
                      <DhStatusBadge v-else tone="cdc" dot title="CDC 任务由 datahub-cdc-listener 常驻消费，不走 cron">
                        常驻流
                      </DhStatusBadge>
                    </td>
                    <td>
                      <div class="dh-cell-stack">
                        <DhStatusBadge :tone="job.enabled ? 'ok' : 'neutral'" dot>
                          {{ job.enabled ? '已启用' : '已停用' }}
                        </DhStatusBadge>
                        <DhStatusBadge :tone="runTone(job.last_status)">{{ job.last_status }}</DhStatusBadge>
                      </div>
                    </td>
                    <td class="muted small">{{ job.last_run_at ?? '—' }}</td>
                    <td class="dh-actions-cell" @click.stop>
                      <DhButton size="sm" variant="ghost" @click="selectJob(job.key); tabModel = 'runs'">
                        运行历史
                      </DhButton>
                      <DhDropdown
                        v-if="canWrite"
                        :items="jobMenuItems(job)"
                        label="任务操作"
                        @select="onJobMenu(job, $event)"
                      >
                        <template #trigger="{ open }">
                          <DhIconButton
                            icon="more-horizontal"
                            label="任务操作"
                            variant="ghost"
                            :aria-expanded="open"
                            aria-haspopup="menu"
                          />
                        </template>
                      </DhDropdown>
                    </td>
                  </tr>
                </template>
                <tr v-if="!jobs.length">
                  <td colspan="7">
                    <DhEmpty
                      :title="canWrite ? '暂无同步任务' : '暂无同步任务'"
                      description="创建第一个同步任务后，可在此查看调度、状态与运行记录。"
                    >
                      <DhButton
                        v-if="canWrite"
                        variant="primary"
                        icon="plus"
                        @click="openCreateDrawer('full')"
                      >
                        新建同步任务
                      </DhButton>
                    </DhEmpty>
                  </td>
                </tr>
              </tbody>
            </table>
          </DhTable>
        </div>
      </div>

      <!-- 实时 CDC -->
      <div
        v-else-if="activeTab === 'cdc'"
        id="source-panel-cdc"
        class="dh-panel"
        role="tabpanel"
        aria-labelledby="source-tab-cdc"
      >
        <div class="card">
          <div class="card-head">
            <div class="dh-card__titles">
              <h2 class="dh-title-with-tip">
                实时 CDC 监控
                <DhTooltip
                  placement="bottom"
                  text="CDC 任务由 datahub-cdc-listener 常驻监听源库变更，每批写入 ClickHouse ODS 成功后才推进断点"
                >
                  <DhIcon name="info" :size="15" class="muted" />
                </DhTooltip>
              </h2>
              <p class="dh-card__desc">
                每批写入 ClickHouse ODS 成功后才推进断点，断线自动指数退避重连。
              </p>
            </div>
            <div class="card-actions">
              <span class="dh-realtime" :class="{ 'is-paused': cdcPaused }">
                <span class="dh-realtime__dot" aria-hidden="true"></span>
                {{ cdcPaused ? '已暂停刷新' : '实时 · 3s' }}
              </span>
              <DhButton
                size="sm"
                :icon="cdcPaused ? 'play' : 'pause'"
                :aria-pressed="cdcPaused"
                @click="toggleCdcPause"
              >
                {{ cdcPaused ? '继续' : '暂停' }}
              </DhButton>
              <DhButton size="sm" icon="refresh" :loading="cdcLoading" @click="loadCdc(true)">
                刷新
              </DhButton>
            </div>
          </div>

          <div class="dh-mini-stats dh-cdc-stats">
            <div v-for="stat in cdcStats" :key="stat.label" class="dh-mini-stat">
              <span class="dh-mini-stat__label">{{ stat.label }}</span>
              <span class="dh-mini-stat__value">{{ stat.value }}</span>
            </div>
          </div>

          <div v-if="cdcError" class="dh-banner dh-banner--danger dh-mt-4" role="alert">
            <DhIcon name="alert" :size="16" />
            <div class="dh-banner__body">{{ cdcError }}</div>
          </div>

          <div v-else-if="cdcLoading && !cdcStreams.length" class="dh-mt-4">
            <DhSkeleton variant="table" :rows="4" :delay="0" />
          </div>

          <DhTable v-else class="dh-mt-4" label="实时 CDC 任务列表">
            <table class="table dh-table-wide">
              <thead>
                <tr>
                  <th scope="col" class="dh-col-expand">
                    <span class="dh-sr-only">展开</span>
                  </th>
                  <th scope="col">任务</th>
                  <th scope="col">状态</th>
                  <th scope="col" class="num">事件（总/写/删）</th>
                  <th scope="col" class="num">延迟</th>
                  <th scope="col">断点</th>
                  <th scope="col">看板刷新</th>
                  <th scope="col">操作</th>
                </tr>
              </thead>
              <tbody>
                <template v-for="item in cdcStreams" :key="item.job_key">
                  <tr :class="{ 'row-active': expandedCdc === item.job_key }">
                    <td class="dh-col-expand">
                      <button
                        class="dh-expand-btn"
                        type="button"
                        :aria-expanded="expandedCdc === item.job_key"
                        :aria-label="`${expandedCdc === item.job_key ? '收起' : '展开'} ${item.job_key} 明细`"
                        @click="toggleExpand(item.job_key)"
                      >
                        <DhIcon
                          :name="expandedCdc === item.job_key ? 'chevron-down' : 'chevron-right'"
                          :size="16"
                        />
                      </button>
                    </td>
                    <td>
                      <div class="dh-mono-strong">{{ item.job_key }}</div>
                      <div class="muted small">{{ item.name }}</div>
                      <div class="muted small">
                        {{ item.source_table }} → {{ item.target }}
                      </div>
                    </td>
                    <td>
                      <DhStatusBadge :tone="cdcTone(item)" dot>
                        {{ cdcStatusLabel(cdcStatusText(item)) }}
                      </DhStatusBadge>
                      <div class="muted small">{{ heartbeatText(item) }}</div>
                      <div v-if="!item.enabled" class="muted small">任务已停用</div>
                    </td>
                    <td class="num">
                      {{ item.state.events_total }} · {{ item.state.events_applied }} ·
                      {{ item.state.deletes_applied }}
                    </td>
                    <td
                      class="num"
                      :class="{
                        'text-warn': item.state.lag_seconds > 10 && item.state.lag_seconds <= 60,
                        'text-danger': item.state.lag_seconds > 60
                      }"
                    >
                      {{ item.state.lag_seconds }}s
                      <div class="muted small">重连 {{ item.state.reconnects }}</div>
                    </td>
                    <td>
                      <button
                        class="dh-link-btn dh-mono-small"
                        type="button"
                        :disabled="!item.state.has_checkpoint"
                        :title="JSON.stringify(item.state.checkpoint)"
                        @click="toggleExpand(item.job_key)"
                      >
                        {{ item.state.has_checkpoint ? checkpointText(item.state.checkpoint) : '—' }}
                      </button>
                    </td>
                    <td class="small">
                      <template v-if="item.state.last_ads_refresh_at">
                        <DhStatusBadge :tone="item.state.last_ads_refresh_ok ? 'ok' : 'danger'" dot>
                          {{ item.state.last_ads_refresh_at.slice(11, 19) }}
                        </DhStatusBadge>
                        <div class="muted">{{ item.state.last_ads_refresh_ms }}ms</div>
                      </template>
                      <span v-else class="muted">—</span>
                    </td>
                    <td class="dh-actions-cell">
                      <template v-if="canWrite">
                        <DhButton
                          size="sm"
                          variant="ghost"
                          :disabled="cdcBusyKey === item.job_key"
                          @click="toggleCdc(item)"
                        >
                          {{ item.enabled ? '停用' : '启用' }}
                        </DhButton>
                        <DhTooltip
                          :text="
                            item.enabled
                              ? '请先停用任务再重置断点'
                              : '清空断点，下次启动从当前时间点监听'
                          "
                        >
                          <span>
                            <DhButton
                              size="sm"
                              variant="ghost"
                              :disabled="
                                cdcBusyKey === item.job_key ||
                                item.enabled ||
                                item.state.status === 'running' ||
                                item.state.status === 'reconnecting'
                              "
                              @click="askResetCheckpoint(item)"
                            >
                              重置断点
                            </DhButton>
                          </span>
                        </DhTooltip>
                      </template>
                    </td>
                  </tr>
                  <tr v-if="expandedCdc === item.job_key" class="dh-cdc-expand">
                    <td colspan="8">
                      <div class="dh-cdc-expand__grid">
                        <div>
                          <div class="dh-cdc-expand__label">断点 checkpoint</div>
                          <DhCode block>{{ checkpointJson(item) }}</DhCode>
                        </div>
                        <div>
                          <div class="dh-cdc-expand__label">运行明细</div>
                          <dl class="dh-def dh-def--tight">
                            <dt>源 → 目标</dt>
                            <dd>
                              {{ item.source_table }} → {{ item.target_schema }}.{{ item.target_table }}
                            </dd>
                            <dt>批大小</dt>
                            <dd>{{ item.batch_size }}</dd>
                            <dt>传输</dt>
                            <dd>{{ item.transport }} / {{ item.connector_type }}</dd>
                            <dt>最近心跳</dt>
                            <dd>{{ item.state.last_heartbeat_at ?? '—' }}</dd>
                            <dt>最近事件</dt>
                            <dd>{{ item.state.last_event_at ?? '—' }}</dd>
                            <dt>启动时间</dt>
                            <dd>{{ item.state.started_at ?? '—' }}</dd>
                            <dt>看板刷新</dt>
                            <dd>
                              {{ item.state.last_ads_refresh_at ?? '—' }}
                              <template v-if="item.state.last_ads_refresh_error">
                                （{{ item.state.last_ads_refresh_error }}）
                              </template>
                            </dd>
                          </dl>
                          <div v-if="item.state.last_error" class="dh-cdc-expand__error" role="alert">
                            <DhIcon name="alert" :size="14" />
                            <span>{{ item.state.last_error }}</span>
                          </div>
                        </div>
                      </div>
                    </td>
                  </tr>
                </template>
                <tr v-if="!cdcStreams.length">
                  <td colspan="8">
                    <DhEmpty
                      title="暂无 CDC 任务"
                      description="选择「实时 CDC cdc」新建任务，或将已有任务「转为 CDC」。"
                    >
                      <DhButton
                        v-if="canWrite"
                        variant="primary"
                        icon="plus"
                        @click="openCreateDrawer('cdc')"
                      >
                        新建 CDC 任务
                      </DhButton>
                    </DhEmpty>
                  </td>
                </tr>
              </tbody>
            </table>
          </DhTable>
        </div>
      </div>

      <!-- 运行历史 -->
      <div
        v-else
        id="source-panel-runs"
        class="dh-panel"
        role="tabpanel"
        aria-labelledby="source-tab-runs"
      >
        <div class="card">
          <div class="card-head">
            <div class="dh-card__titles">
              <h2>运行历史</h2>
              <p class="dh-card__desc">展示所选任务最近 10 次运行记录。</p>
            </div>
            <div class="card-actions">
              <DhSelect
                size="sm"
                :model-value="activeJob"
                :options="jobOptions"
                placeholder="选择任务"
                aria-label="选择任务"
                @update:model-value="selectJob"
              />
              <DhButton
                size="sm"
                icon="refresh"
                :loading="runsLoading"
                :disabled="!activeJob"
                @click="selectJob(activeJob)"
              >
                刷新
              </DhButton>
            </div>
          </div>

          <div v-if="runsError" class="dh-banner dh-banner--danger" role="alert">
            <DhIcon name="alert" :size="16" />
            <div class="dh-banner__body">{{ runsError }}</div>
          </div>

          <div v-else-if="runsLoading && !runs.length">
            <DhSkeleton variant="table" :rows="5" :delay="0" />
          </div>

          <DhTable v-else label="运行历史">
            <table class="table dh-table-wide">
              <thead>
                <tr>
                  <th scope="col" class="num">ID</th>
                  <th scope="col">触发</th>
                  <th scope="col">状态</th>
                  <th scope="col">开始</th>
                  <th scope="col">结束</th>
                  <th scope="col" class="num">耗时</th>
                  <th scope="col" class="num">读 / 写</th>
                  <th scope="col">错误</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="run in runs" :key="run.id">
                  <td class="num dh-mono-small">#{{ run.id }}</td>
                  <td>{{ run.trigger_type }}</td>
                  <td><DhStatusBadge :tone="runTone(run.status)">{{ run.status }}</DhStatusBadge></td>
                  <td class="muted small">{{ run.started_at ?? '—' }}</td>
                  <td class="muted small">{{ run.finished_at ?? '—' }}</td>
                  <td class="num">{{ formatDuration(run) }}</td>
                  <td class="num">{{ run.rows_read }} / {{ run.rows_written }}</td>
                  <td class="muted small dh-error-cell" :title="run.error_msg">
                    {{ run.error_msg || '—' }}
                  </td>
                </tr>
                <tr v-if="!runs.length">
                  <td colspan="8">
                    <DhEmpty
                      :title="activeJob ? '暂无运行记录' : '请选择任务'"
                      :description="
                        activeJob
                          ? '该任务尚未产生运行记录。'
                          : '从上方选择任务后查看其运行历史。'
                      "
                    />
                  </td>
                </tr>
              </tbody>
            </table>
          </DhTable>
        </div>
      </div>
    </template>

    <!-- 新建同步任务抽屉 -->
    <DhDrawer
      v-model="drawerOpen"
      title="新建同步任务"
      :loading="creatingJob"
      @close="closeDrawer"
    >
      <form class="dh-job-form" @submit.prevent="submitJob">
        <div v-if="jobFormError" class="dh-banner dh-banner--danger" role="alert">
          <DhIcon name="alert" :size="16" />
          <div class="dh-banner__body">{{ jobFormError }}</div>
        </div>
        <div v-if="jobForm.mode === 'cdc'" class="dh-banner">
          <DhIcon name="info" :size="16" />
          <div class="dh-banner__body">
            实时 CDC 模式：由 datahub-cdc-listener 常驻监听源库变更（不走 cron），写入 ODS 后自动触发
            dbt/ADS 刷新；MySQL 需 log_bin=ON + binlog_format=ROW + binlog_row_image=FULL，PostgreSQL
            需 wal_level=logical 且账号具备复制权限。
          </div>
        </div>

        <section class="dh-form-group">
          <h3 class="dh-form-group__title">基础信息</h3>
          <div class="dh-form-grid">
            <DhField label="任务 Key" required :error="fieldErrors.key" v-slot="field">
              <DhInput
                :id="field.id"
                v-model="jobForm.key"
                maxlength="63"
                placeholder="如 ods_work_order_cdc"
                :invalid="Boolean(fieldErrors.key)"
                :aria-describedby="field.describedBy"
              />
            </DhField>
            <DhField label="任务名称" v-slot="field">
              <DhInput
                :id="field.id"
                v-model="jobForm.name"
                maxlength="128"
                placeholder="默认同 Key"
                :aria-describedby="field.describedBy"
              />
            </DhField>
            <DhField label="同步模式" v-slot="field">
              <DhSelect
                :id="field.id"
                v-model="jobForm.mode"
                :options="modeOptions"
                :aria-describedby="field.describedBy"
              />
            </DhField>
            <DhField label="创建后启用" hint="关闭时仅保存配置不启动调度" v-slot="field">
              <div class="dh-switch-row">
                <DhSwitch
                  :id="field.id"
                  v-model="jobForm.enabled"
                  :aria-describedby="field.describedBy"
                  aria-label="创建后启用"
                />
                <span>{{ jobForm.enabled ? '启用' : '停用' }}</span>
              </div>
            </DhField>
          </div>
        </section>

        <section class="dh-form-group">
          <h3 class="dh-form-group__title">来源与目标</h3>
          <div class="dh-form-grid">
            <DhField label="连接名" v-slot="field">
              <DhSelect
                :id="field.id"
                v-model="jobForm.connection_name"
                :options="connectionOptions"
                :aria-describedby="field.describedBy"
              />
            </DhField>
            <DhField
              :label="jobForm.mode === 'cdc' ? '源表（表名或 Kafka topic）' : '源表'"
              required
              :error="fieldErrors.sourceTable"
              :hint="jobForm.mode === 'cdc' ? '自动带出 ods_cdc_* 默认目标表' : '源库中的表名，如 work_order'"
              v-slot="field"
            >
              <DhInput
                :id="field.id"
                :model-value="jobForm.source_table"
                maxlength="128"
                placeholder="如 work_order"
                :invalid="Boolean(fieldErrors.sourceTable)"
                :aria-describedby="field.describedBy"
                @update:model-value="onSourceTableInput"
              />
            </DhField>
            <DhField label="目标 Schema" v-slot="field">
              <DhSelect
                :id="field.id"
                v-model="jobForm.target_schema"
                :options="schemaOptions"
                :aria-describedby="field.describedBy"
              />
            </DhField>
            <DhField label="目标表名" v-slot="field">
              <DhInput
                :id="field.id"
                v-model="jobForm.target_table"
                maxlength="128"
                :placeholder="`自动生成，如 ${jobForm.mode === 'cdc' ? 'ods_cdc_xxx' : 'ods_xxx'}`"
                :aria-describedby="field.describedBy"
              />
            </DhField>
          </div>
        </section>

        <section class="dh-form-group">
          <h3 class="dh-form-group__title">高级</h3>
          <div class="dh-form-grid">
            <DhField label="批大小" hint="100 – 100000" v-slot="field">
              <DhInput
                :id="field.id"
                type="number"
                min="100"
                max="100000"
                step="100"
                :model-value="String(jobForm.batch_size)"
                :aria-describedby="field.describedBy"
                @update:model-value="jobForm.batch_size = Number($event) || 0"
              />
            </DhField>
            <DhField
              label="调度 Cron"
              :hint="jobForm.mode === 'cdc' ? 'CDC 不使用 cron' : '5 段 cron 表达式，如 0 2 * * *'"
              v-slot="field"
            >
              <DhInput
                :id="field.id"
                v-model="jobForm.schedule_cron"
                maxlength="64"
                :disabled="jobForm.mode === 'cdc'"
                :placeholder="jobForm.mode === 'cdc' ? 'CDC 任务不使用' : '0 2 * * *'"
                :aria-describedby="field.describedBy"
              />
            </DhField>
          </div>
          <DhField
            label="字段映射（可选，JSON）"
            :error="fieldErrors.fieldMapping"
            hint='JSON 对象，如 {"src_col": "dst_col"}'
            v-slot="field"
          >
            <DhTextarea
              :id="field.id"
              v-model="jobForm.field_mapping_text"
              :rows="3"
              placeholder='{"src_col": "dst_col"}'
              :invalid="Boolean(fieldErrors.fieldMapping)"
              :aria-describedby="field.describedBy"
            />
          </DhField>
        </section>
      </form>

      <template #footer>
        <DhButton :disabled="creatingJob" @click="closeDrawer">取消</DhButton>
        <DhButton variant="primary" :loading="creatingJob" @click="submitJob">
          {{ creatingJob ? '创建中…' : '创建任务' }}
        </DhButton>
      </template>
    </DhDrawer>

    <DhConfirm
      v-model="confirmState.open"
      :title="confirmState.title"
      :message="confirmState.message"
      :confirm-text="confirmState.confirmText"
      :danger="confirmState.danger"
      :loading="confirmState.loading"
      @confirm="runConfirm"
    />
  </section>
</template>

<style scoped>
.dh-source-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--dh-space-4);
  flex-wrap: wrap;
}

.dh-source-head__main {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}

.dh-source-head__title {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.dh-source-head__title h1 {
  margin: 0;
}

.dh-source-head__desc {
  margin: 0;
  color: var(--dh-color-text-muted);
  font: var(--dh-text-sm);
}

.dh-detail-skeleton {
  display: flex;
  flex-direction: column;
  gap: var(--dh-space-4);
}

.dh-mono-strong {
  font-family: var(--dh-font-mono);
  font-size: 12.5px;
  font-weight: 600;
  color: var(--dh-color-text);
}

.dh-mono-small {
  font-family: var(--dh-font-mono);
  font-size: 12px;
  color: var(--dh-color-text-secondary);
}

.dh-cell-stack {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 4px;
}

.dh-actions-cell {
  white-space: nowrap;
}

.dh-actions-cell > * {
  margin-right: 4px;
}

.dh-actions-cell > *:last-child {
  margin-right: 0;
}

.dh-row-click {
  cursor: pointer;
}

.dh-title-with-tip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.dh-cdc-stats {
  margin-bottom: var(--dh-space-2);
}

.dh-col-expand {
  width: 36px;
  padding-right: 0 !important;
}

.dh-expand-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 26px;
  height: 26px;
  padding: 0;
  border: none;
  border-radius: var(--dh-radius-sm);
  background: transparent;
  color: var(--dh-color-text-muted);
  cursor: pointer;
}

.dh-expand-btn:hover {
  background: var(--dh-color-surface-hover);
  color: var(--dh-color-text);
}

.dh-expand-btn:focus-visible {
  outline: none;
  box-shadow: var(--dh-focus-ring);
}

.dh-cdc-expand td {
  background: var(--dh-color-surface-subtle);
  padding: var(--dh-space-4);
  height: auto;
}

.dh-cdc-expand__grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  gap: var(--dh-space-4);
}

.dh-cdc-expand__label {
  margin-bottom: 6px;
  color: var(--dh-color-text-muted);
  font: var(--dh-text-overline);
  letter-spacing: var(--dh-tracking-overline);
}

.dh-cdc-expand__error {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  margin-top: var(--dh-space-3);
  padding: 8px 10px;
  border: 1px solid var(--dh-color-danger-border);
  border-radius: var(--dh-radius-sm);
  background: var(--dh-color-danger-bg);
  color: var(--dh-color-danger);
  font: var(--dh-text-caption);
  word-break: break-all;
}

.dh-def--tight {
  gap: 6px 10px;
  font-size: 12px;
}

.dh-def--tight dt {
  white-space: nowrap;
}

.dh-error-cell {
  max-width: 200px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.dh-mt-4 {
  margin-top: var(--dh-space-4);
}

.dh-job-form {
  display: flex;
  flex-direction: column;
  gap: var(--dh-space-5);
}

.dh-form-group {
  display: flex;
  flex-direction: column;
  gap: var(--dh-space-3);
  padding-bottom: var(--dh-space-4);
  border-bottom: 1px solid var(--dh-color-divider);
}

.dh-form-group:last-child {
  padding-bottom: 0;
  border-bottom: none;
}

.dh-form-group__title {
  margin: 0;
  color: var(--dh-color-text-secondary);
  font: var(--dh-text-overline);
  letter-spacing: var(--dh-tracking-overline);
}

.dh-form-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--dh-space-3) var(--dh-space-4);
}

.dh-switch-row {
  display: flex;
  align-items: center;
  gap: 8px;
  min-height: var(--dh-field-height);
  color: var(--dh-color-text-secondary);
  font: var(--dh-text-sm);
}

@media (max-width: 767px) {
  .dh-cdc-expand__grid,
  .dh-form-grid {
    grid-template-columns: 1fr;
  }
}
@media (max-width: 640px) {
  .dh-expand-btn {
    width: 44px;
    height: 44px;
  }
}
</style>
