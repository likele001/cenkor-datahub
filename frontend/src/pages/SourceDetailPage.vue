<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { RouterLink, useRoute } from 'vue-router'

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
import { notify } from '@/stores/notify'
import { useUserStore } from '@/stores/user'

const route = useRoute()
const user = useUserStore()
const sourceKey = String(route.params.key ?? '')
const canWrite = computed(() => user.has('datahub:source:write'))

const detail = ref<SourceDetail | null>(null)
const connectors = ref<ConnectorInfo[]>([])
const loading = ref(true)
const errorMessage = ref('')
const activeJob = ref('')
const runs = ref<RunItem[]>([])
const runsLoading = ref(false)

/* ---------- 实时 CDC 监控 ---------- */
const cdcStreams = ref<CdcStreamItem[]>([])
const cdcSummary = ref<CdcSummary | null>(null)
const cdcLoading = ref(false)
const cdcError = ref('')
const cdcBusyKey = ref('')
let cdcTimer: number | undefined

/* ---------- 新建同步任务 ---------- */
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
const creatingJob = ref(false)
const jobFormError = ref('')

const supportedModes = computed<string[]>(() => {
  const type = detail.value?.source_type ?? ''
  const info = connectors.value.find((c) => c.type_key === type)
  return info?.supported_modes?.length ? info.supported_modes : ['full', 'incremental', 'cdc']
})

const MODE_LABELS: Record<string, string> = {
  full: '全量 full',
  incremental: '增量 incremental',
  cdc: '实时 CDC cdc'
}

watch(supportedModes, (modes) => {
  if (!modes.includes(jobForm.mode)) jobForm.mode = modes[0] as JobCreatePayload['mode']
})

async function load(): Promise<void> {
  loading.value = true
  errorMessage.value = ''
  try {
    detail.value = await getSource(sourceKey)
    if (detail.value.jobs.length) await selectJob(detail.value.jobs[0].key)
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

async function selectJob(key: string): Promise<void> {
  activeJob.value = key
  runsLoading.value = true
  try {
    runs.value = (await listSyncRuns(key, 1, 10)).items
  } catch {
    runs.value = []
  } finally {
    runsLoading.value = false
  }
}

async function loadCdc(): Promise<void> {
  cdcLoading.value = true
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

function cdcDotClass(item: CdcStreamItem): string {
  if (item.state.healthy) return 'dot-ok'
  if (item.state.status === 'error') return 'dot-danger'
  if (item.state.status === 'reconnecting' || item.state.status === 'pending') return 'dot-off'
  return 'dot-idle'
}

function checkpointText(value: Record<string, unknown>): string {
  if (!value || !Object.keys(value).length) return '—'
  const text = JSON.stringify(value)
  return text.length > 46 ? `${text.slice(0, 43)}…` : text
}

async function toggleCdc(item: CdcStreamItem): Promise<void> {
  if (!canWrite.value || cdcBusyKey.value) return
  cdcBusyKey.value = item.job_key
  try {
    await updateSyncJob(item.job_key, { enabled: !item.enabled })
    notify('success', `${item.job_key} 已${item.enabled ? '停用' : '启用'}`)
    await Promise.all([loadCdc(), load()])
  } catch (error) {
    if (error instanceof ApiFailure) notify('error', error.message, error.traceId)
  } finally {
    cdcBusyKey.value = ''
  }
}

async function resetCheckpoint(item: CdcStreamItem): Promise<void> {
  if (!canWrite.value || cdcBusyKey.value) return
  if (!window.confirm(`确认清空 ${item.job_key} 的 CDC 断点并重置状态？下次启动将从当前时间点重新监听。`)) {
    return
  }
  cdcBusyKey.value = item.job_key
  try {
    await resetCdcCheckpoint(item.job_key)
    notify('success', `${item.job_key} 断点已重置`)
    await loadCdc()
  } catch (error) {
    if (error instanceof ApiFailure) notify('error', error.message, error.traceId)
  } finally {
    cdcBusyKey.value = ''
  }
}

async function switchToCdc(job: JobItem): Promise<void> {
  if (!canWrite.value) return
  if (!window.confirm(`将任务 ${job.key} 切换为实时 CDC（mode=cdc）？任务会先停用，确认源库 binlog/WAL 就绪后再启用。`)) {
    return
  }
  try {
    await updateSyncJob(job.key, { mode: 'cdc', enabled: false })
    notify('success', `${job.key} 已切换为实时 CDC（请配置源库 binlog/WAL 后启用）`)
    await Promise.all([load(), loadCdc()])
  } catch (error) {
    if (error instanceof ApiFailure) notify('error', error.message, error.traceId)
  }
}

async function removeJob(job: JobItem): Promise<void> {
  if (!canWrite.value) return
  if (!window.confirm(`确认删除同步任务 ${job.key}？（软删除，历史运行记录保留）`)) return
  try {
    await deleteSyncJob(job.key)
    notify('success', `${job.key} 已删除`)
    if (activeJob.value === job.key) activeJob.value = ''
    await Promise.all([load(), loadCdc()])
  } catch (error) {
    if (error instanceof ApiFailure) notify('error', error.message, error.traceId)
  }
}

function defaultTargetTable(): string {
  const prefix = jobForm.mode === 'cdc' ? 'ods_cdc_' : 'ods_'
  const base = detail.value?.key ?? 'source'
  const table = jobForm.source_table.trim().replace(/[^A-Za-z0-9_]/g, '_') || 'table'
  return `${prefix}${base}_${table}`.toLowerCase()
}

function onSourceTableInput(): void {
  if (!jobForm.target_table || jobForm.target_table.startsWith('ods_')) {
    jobForm.target_table = defaultTargetTable()
  }
}

async function submitJob(): Promise<void> {
  jobFormError.value = ''
  if (!canWrite.value) return
  const key = jobForm.key.trim()
  const name = jobForm.name.trim() || key
  const sourceTable = jobForm.source_table.trim()
  const targetTable = jobForm.target_table.trim() || defaultTargetTable()
  if (!/^[a-z][a-z0-9_]{1,62}$/.test(key)) {
    jobFormError.value = '任务 key 须以小写字母开头，仅含小写字母/数字/下划线，长度 2-63'
    return
  }
  if (!sourceTable) {
    jobFormError.value = '请填写源表（CDC 模式下为源表名 / Kafka topic）'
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
      jobFormError.value = '字段映射需为 JSON 对象，如 {"src_col": "dst_col"}'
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
    notify('success', `同步任务 ${key} 已创建${jobForm.mode === 'cdc' ? '（CDC 任务由 datahub-cdc-listener 常驻消费）' : ''}`)
    jobForm.key = ''
    jobForm.name = ''
    jobForm.source_table = ''
    jobForm.target_table = ''
    jobForm.field_mapping_text = ''
    await Promise.all([load(), loadCdc()])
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
  await Promise.all([load(), loadConnectors(), loadCdc()])
  cdcTimer = window.setInterval(() => {
    if (document.visibilityState === 'visible') void loadCdc()
  }, 3000)
})

onBeforeUnmount(() => {
  if (cdcTimer) window.clearInterval(cdcTimer)
})
</script>

<template>
  <section class="page">
    <div class="card">
      <div class="card-head">
        <h2>{{ detail?.name ?? sourceKey }}</h2>
        <RouterLink to="/source" class="link">返回列表</RouterLink>
      </div>
      <p v-if="errorMessage" class="empty">{{ errorMessage }}</p>
      <p v-else-if="loading" class="empty">加载中…</p>
      <div v-else-if="detail" class="detail-grid">
        <div><span class="muted">Key</span><strong>{{ detail.key }}</strong></div>
        <div><span class="muted">类型</span><strong>{{ detail.source_type }}</strong></div>
        <div><span class="muted">业务域</span><strong>{{ detail.biz_domain }}</strong></div>
        <div><span class="muted">状态</span><strong>{{ detail.status }}</strong></div>
        <div class="span-2">
          <span class="muted">说明</span><strong>{{ detail.description || '—' }}</strong>
        </div>
      </div>
    </div>

    <div class="card">
      <div class="card-head"><h2>连接</h2></div>
      <table class="table">
        <thead>
          <tr>
            <th>名称</th>
            <th>角色</th>
            <th>状态</th>
            <th>凭据</th>
            <th>最近测试</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="conn in detail?.connections ?? []" :key="conn.name">
            <td>{{ conn.name }}</td>
            <td>{{ conn.conn_role }}</td>
            <td>{{ conn.status }}</td>
            <td>{{ conn.has_secret ? '已配置（加密存储）' : '未配置' }}</td>
            <td class="muted">{{ conn.last_tested_at ?? '—' }}</td>
          </tr>
          <tr v-if="!detail?.connections?.length">
            <td colspan="5" class="empty">暂无连接</td>
          </tr>
        </tbody>
      </table>
    </div>

    <div class="card">
      <div class="card-head">
        <h2>同步任务</h2>
        <span class="muted">支持 full / incremental / cdc 三种模式</span>
      </div>
      <table class="table">
        <thead>
          <tr>
            <th>Key</th>
            <th>模式</th>
            <th>源表 → 目标表</th>
            <th>调度</th>
            <th>启用</th>
            <th>最近状态</th>
            <th class="num">最近运行</th>
            <th></th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="job in detail?.jobs ?? []"
            :key="job.key"
            :class="{ 'row-active': job.key === activeJob }"
          >
            <td>{{ job.key }}</td>
            <td>
              <span class="badge" :class="{ 'badge-cdc': job.mode === 'cdc' }">{{ job.mode }}</span>
            </td>
            <td class="muted">{{ job.source_table }} → {{ job.target_table }}</td>
            <td>
              <code v-if="job.mode !== 'cdc'">{{ job.schedule_cron }}</code>
              <span v-else class="muted" title="CDC 任务由 datahub-cdc-listener 常驻消费，不走 cron">常驻流</span>
            </td>
            <td>{{ job.enabled ? '是' : '否' }}</td>
            <td>{{ job.last_status }}</td>
            <td class="muted">{{ job.last_run_at ?? '—' }}</td>
            <td class="actions-cell">
              <button class="btn ghost small" type="button" @click="selectJob(job.key)">
                运行历史
              </button>
              <button
                v-if="canWrite && job.mode !== 'cdc' && supportedModes.includes('cdc')"
                class="btn ghost small"
                type="button"
                @click="switchToCdc(job)"
              >
                转为 CDC
              </button>
              <button
                v-if="canWrite"
                class="btn danger small"
                type="button"
                @click="removeJob(job)"
              >
                删除
              </button>
            </td>
          </tr>
          <tr v-if="!detail?.jobs?.length">
            <td colspan="8" class="empty">暂无同步任务</td>
          </tr>
        </tbody>
      </table>
    </div>

    <div class="card">
      <div class="card-head">
        <h2>实时 CDC 监控</h2>
        <div class="card-actions">
          <span v-if="cdcSummary" class="muted cdc-summary">
            共 {{ cdcSummary.total }} · 运行 {{ cdcSummary.running }} · 重连中 {{ cdcSummary.reconnecting }} ·
            已停止 {{ cdcSummary.stopped }} · 健康 {{ cdcSummary.healthy }}
          </span>
          <button class="btn ghost small" type="button" @click="loadCdc">刷新</button>
        </div>
      </div>
      <p v-if="cdcError" class="empty">{{ cdcError }}</p>
      <p v-else-if="cdcLoading && !cdcStreams.length" class="empty">加载中…</p>
      <table v-else class="table">
        <thead>
          <tr>
            <th>任务</th>
            <th>传输</th>
            <th>源表 → 目标</th>
            <th>状态</th>
            <th class="num">事件（总/写/删）</th>
            <th class="num">延迟</th>
            <th class="num">重连</th>
            <th>最近心跳 / 事件</th>
            <th>断点</th>
            <th>看板刷新</th>
            <th></th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="item in cdcStreams" :key="item.job_key">
            <td>
              <strong>{{ item.job_key }}</strong>
              <div class="muted small">{{ item.name }}</div>
            </td>
            <td><span class="badge">{{ item.transport }}</span></td>
            <td class="muted">
              {{ item.source_table }} → {{ item.target }}
              <div class="small">batch={{ item.batch_size }}</div>
            </td>
            <td>
              <span class="dot" :class="cdcDotClass(item)" />
              {{ cdcStatusLabel(cdcStatusText(item)) }}
              <div v-if="!item.enabled" class="muted small">任务已停用</div>
            </td>
            <td class="num">
              {{ item.state.events_total }} / {{ item.state.events_applied }} / {{ item.state.deletes_applied }}
            </td>
            <td class="num">
              {{ item.state.lag_seconds }}s
              <div v-if="item.state.heartbeat_age_seconds !== null" class="muted small">
                心跳 {{ item.state.heartbeat_age_seconds }}s 前
              </div>
            </td>
            <td class="num">{{ item.state.reconnects }}</td>
            <td class="muted small">
              <div>心跳 {{ item.state.last_heartbeat_at ?? '—' }}</div>
              <div>事件 {{ item.state.last_event_at ?? '—' }}</div>
              <div v-if="item.state.last_error" class="cdc-error-text" :title="item.state.last_error">
                {{ item.state.last_error.slice(0, 60) }}
              </div>
            </td>
            <td class="muted small" :title="JSON.stringify(item.state.checkpoint)">
              <template v-if="item.state.has_checkpoint">
                {{ checkpointText(item.state.checkpoint) }}
              </template>
              <template v-else>—</template>
            </td>
            <td class="muted small">
              <template v-if="item.state.last_ads_refresh_at">
                <span class="dot" :class="item.state.last_ads_refresh_ok ? 'dot-ok' : 'dot-danger'" />
                {{ item.state.last_ads_refresh_at.slice(11, 19) }}
                <div>{{ item.state.last_ads_refresh_ms }}ms</div>
              </template>
              <template v-else>—</template>
            </td>
            <td class="actions-cell">
              <button
                v-if="canWrite"
                class="btn ghost small"
                type="button"
                :disabled="cdcBusyKey === item.job_key"
                @click="toggleCdc(item)"
              >
                {{ item.enabled ? '停用' : '启用' }}
              </button>
              <button
                v-if="canWrite"
                class="btn ghost small"
                type="button"
                :disabled="
                  cdcBusyKey === item.job_key ||
                  item.enabled ||
                  item.state.status === 'running' ||
                  item.state.status === 'reconnecting'
                "
                :title="item.enabled ? '请先停用任务再重置断点' : '清空断点，下次启动从当前时间点监听'"
                @click="resetCheckpoint(item)"
              >
                重置断点
              </button>
            </td>
          </tr>
          <tr v-if="!cdcStreams.length">
            <td colspan="11" class="empty">
              暂无 CDC 任务。可在下方「新建同步任务」选择「实时 CDC cdc」创建，或将已有任务「转为 CDC」。
            </td>
          </tr>
        </tbody>
      </table>
      <p class="muted small cdc-tip">
        说明：CDC 任务由独立进程 <code>datahub-cdc-listener</code> 监听（MySQL binlog / PostgreSQL logical replication /
        Kafka Debezium），每批写入 ClickHouse ODS 成功后才推进断点，断线自动指数退避重连；状态每 3 秒自动刷新。
      </p>
    </div>

    <div v-if="canWrite" class="card">
      <div class="card-head">
        <h2>新建同步任务</h2>
        <span class="muted">源：{{ sourceKey }}（{{ detail?.source_type ?? '—' }}）</span>
      </div>
      <div class="job-form">
        <label class="field">
          <span>任务 Key</span>
          <input v-model="jobForm.key" maxlength="63" placeholder="如 ods_work_order_cdc" />
        </label>
        <label class="field">
          <span>任务名称</span>
          <input v-model="jobForm.name" maxlength="128" placeholder="默认同 Key" />
        </label>
        <label class="field">
          <span>同步模式</span>
          <select v-model="jobForm.mode" class="input">
            <option v-for="mode in supportedModes" :key="mode" :value="mode">
              {{ MODE_LABELS[mode] ?? mode }}
            </option>
          </select>
        </label>
        <label class="field">
          <span>连接名</span>
          <select v-model="jobForm.connection_name" class="input">
            <option v-for="conn in detail?.connections ?? []" :key="conn.name" :value="conn.name">
              {{ conn.name }}
            </option>
          </select>
        </label>
        <label class="field">
          <span>源表{{ jobForm.mode === 'cdc' ? '（MySQL/PG 表名或 Kafka topic）' : '' }}</span>
          <input
            v-model="jobForm.source_table"
            maxlength="128"
            placeholder="如 work_order"
            @input="onSourceTableInput"
          />
        </label>
        <label class="field">
          <span>目标表名</span>
          <input v-model="jobForm.target_table" maxlength="128" placeholder="自动生成，如 ods_cdc_xxx" />
        </label>
        <label class="field">
          <span>目标 Schema</span>
          <select v-model="jobForm.target_schema" class="input">
            <option value="ods">ods</option>
            <option value="dwd">dwd</option>
            <option value="dws">dws</option>
            <option value="ads">ads</option>
          </select>
        </label>
        <label class="field">
          <span>批大小</span>
          <input v-model.number="jobForm.batch_size" type="number" min="100" max="100000" step="100" />
        </label>
        <label class="field">
          <span>调度 Cron{{ jobForm.mode === 'cdc' ? '（CDC 任务不使用）' : '' }}</span>
          <input v-model="jobForm.schedule_cron" maxlength="64" :disabled="jobForm.mode === 'cdc'" />
        </label>
        <label class="field">
          <span>字段映射（可选，JSON）</span>
          <input v-model="jobForm.field_mapping_text" placeholder='{"src_col":"dst_col"}' />
        </label>
        <label class="field checkbox-field">
          <span>创建后启用</span>
          <input v-model="jobForm.enabled" type="checkbox" />
        </label>
      </div>
      <p v-if="jobForm.mode === 'cdc'" class="muted small cdc-tip">
        实时 CDC 模式：由 <code>datahub-cdc-listener</code> 常驻监听源库变更（不走 cron），写入 ODS 后自动触发 dbt/ADS
        刷新；MySQL 需 <code>log_bin=ON + binlog_format=ROW + binlog_row_image=FULL</code>，PostgreSQL 需
        <code>wal_level=logical</code> 且账号具备复制权限。
      </p>
      <p v-if="jobFormError" class="form-error">{{ jobFormError }}</p>
      <div class="card-actions job-form-actions">
        <button class="btn primary" type="button" :disabled="creatingJob" @click="submitJob">
          {{ creatingJob ? '创建中…' : '创建任务' }}
        </button>
      </div>
    </div>

    <div class="card">
      <div class="card-head">
        <h2>运行历史</h2>
        <span class="muted">{{ activeJob || '未选择任务' }}</span>
      </div>
      <table class="table">
        <thead>
          <tr>
            <th class="num">ID</th>
            <th>触发</th>
            <th>状态</th>
            <th>开始</th>
            <th>结束</th>
            <th class="num">读 / 写</th>
            <th>错误</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="run in runs" :key="run.id">
            <td class="num">{{ run.id }}</td>
            <td>{{ run.trigger_type }}</td>
            <td>{{ run.status }}</td>
            <td class="muted">{{ run.started_at ?? '—' }}</td>
            <td class="muted">{{ run.finished_at ?? '—' }}</td>
            <td class="num">{{ run.rows_read }} / {{ run.rows_written }}</td>
            <td class="muted truncate" :title="run.error_msg">{{ run.error_msg || '—' }}</td>
          </tr>
          <tr v-if="runsLoading">
            <td colspan="7" class="empty">加载中…</td>
          </tr>
          <tr v-else-if="!runs.length">
            <td colspan="7" class="empty">暂无运行记录</td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>

<style scoped>
.actions-cell {
  white-space: nowrap;
}

.actions-cell .btn {
  margin-right: 4px;
}

.badge-cdc {
  background: #ecfdf5;
  color: #047857;
}

.cdc-summary {
  font-size: 12px;
}

.cdc-error-text {
  color: var(--danger);
  max-width: 220px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.cdc-tip {
  margin: 10px 0 0;
  line-height: 1.6;
}

.dot-danger {
  background: var(--danger);
}

.dot-idle {
  background: #cbd5e1;
}

.job-form {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(200px, 1fr));
  gap: 12px 16px;
  align-items: end;
}

.job-form .field input,
.job-form .field select {
  min-width: 0;
  width: 100%;
  box-sizing: border-box;
}

.checkbox-field {
  flex-direction: row;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.checkbox-field input[type='checkbox'] {
  width: 16px;
  height: 16px;
}

.job-form-actions {
  margin-top: 12px;
  justify-content: flex-end;
}
</style>
