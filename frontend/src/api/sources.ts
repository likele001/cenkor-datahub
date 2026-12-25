import { http } from '@/api/http'

export interface Paged<T> {
  items: T[]
  total: number
  page: number
  page_size: number
}

export interface ConnectorInfo {
  type_key: string
  supported_modes: string[]
  third_party: boolean
  description: string
  max_batch_rows: number
}

export interface SourceItem {
  key: string
  name: string
  source_type: string
  biz_domain: string
  description: string
  status: string
  job_count: number
  created_at: string | null
  updated_at: string | null
}

export interface ConnectionItem {
  name: string
  config: Record<string, unknown>
  has_secret: boolean
  conn_role: string
  status: string
  last_tested_at: string | null
  test_result: Record<string, unknown>
}

export interface JobItem {
  key: string
  name: string
  mode: string
  source_table: string
  target_schema: string
  target_table: string
  batch_size: number
  schedule_cron: string
  enabled: boolean
  last_run_at: string | null
  last_status: string
}

export interface SourceDetail extends SourceItem {
  connections: ConnectionItem[]
  jobs: JobItem[]
}

export interface RunItem {
  id: number
  trigger_type: string
  status: string
  started_at: string | null
  finished_at: string | null
  rows_read: number
  rows_written: number
  error_msg: string
  trace_id: string
}

export function listConnectors(): Promise<{ items: ConnectorInfo[] }> {
  return http.get<{ items: ConnectorInfo[] }>('/sources/connectors', undefined, true)
}

export function listSources(params: {
  domain?: string
  type?: string
  status?: string
  page?: number
  page_size?: number
}): Promise<Paged<SourceItem>> {
  return http.get<Paged<SourceItem>>('/sources', params)
}

export function getSource(key: string): Promise<SourceDetail> {
  return http.get<SourceDetail>(`/sources/${encodeURIComponent(key)}`)
}

export function listSyncRuns(key: string, page = 1, pageSize = 20): Promise<Paged<RunItem>> {
  return http.get<Paged<RunItem>>(`/sync-jobs/${encodeURIComponent(key)}/runs`, {
    page,
    page_size: pageSize
  })
}

/* ---------- P1-6 实时 CDC ---------- */

export interface CdcStreamState {
  status: string
  healthy: boolean
  checkpoint: Record<string, unknown>
  has_checkpoint: boolean
  events_total: number
  events_applied: number
  deletes_applied: number
  last_event_at: string | null
  last_batch_at: string | null
  last_heartbeat_at: string | null
  heartbeat_age_seconds: number | null
  lag_seconds: number
  reconnects: number
  last_error: string
  started_at: string | null
  updated_at: string | null
  last_ads_refresh_at: string | null
  last_ads_refresh_ok: boolean
  last_ads_refresh_ms: number
  last_ads_refresh_error: string
}

export interface CdcStreamItem {
  job_id: number
  key: string
  job_key: string
  name: string
  source_key: string
  source_type: string
  source_table: string
  target_schema: string
  target_table: string
  target: string
  batch_size: number
  enabled: boolean
  transport: string
  connector_type: string
  last_status: string
  last_run_at: string | null
  state: CdcStreamState
  is_cdc?: boolean
}

export interface CdcSummary {
  total: number
  running: number
  reconnecting: number
  stopped: number
  pending: number
  error: number
  healthy: number
  [key: string]: number
}

export interface CdcStreamList {
  items: CdcStreamItem[]
  total: number
  summary: CdcSummary
}

export interface JobCreatePayload {
  key: string
  source_key: string
  connection_name?: string
  name: string
  mode: 'full' | 'incremental' | 'cdc'
  source_table: string
  target_schema?: string
  target_table: string
  field_mapping?: Record<string, string>
  batch_size?: number
  schedule_cron?: string
  enabled?: boolean
}

export interface JobUpdatePayload {
  connection_name?: string
  name?: string
  mode?: 'full' | 'incremental' | 'cdc'
  source_table?: string
  target_schema?: string
  target_table?: string
  field_mapping?: Record<string, string>
  batch_size?: number
  schedule_cron?: string
  enabled?: boolean
}

export function listCdcStreams(params?: {
  source_key?: string
  status?: string
}): Promise<CdcStreamList> {
  return http.get<CdcStreamList>('/cdc/streams', params, true)
}

export function getCdcStream(key: string): Promise<CdcStreamItem> {
  return http.get<CdcStreamItem>(`/cdc/streams/${encodeURIComponent(key)}`)
}

export function resetCdcCheckpoint(
  key: string
): Promise<{ reset: boolean; job_key: string; stream: CdcStreamItem }> {
  return http.post<{ reset: boolean; job_key: string; stream: CdcStreamItem }>(
    `/cdc/streams/${encodeURIComponent(key)}/reset-checkpoint`
  )
}

export function createSyncJob(payload: JobCreatePayload): Promise<JobItem> {
  return http.post<JobItem>('/sync-jobs', payload)
}

export function updateSyncJob(key: string, payload: JobUpdatePayload): Promise<JobItem> {
  return http.put<JobItem>(`/sync-jobs/${encodeURIComponent(key)}`, payload)
}

export function deleteSyncJob(key: string): Promise<{ deleted: boolean; key: string }> {
  return http.del<{ deleted: boolean; key: string }>(`/sync-jobs/${encodeURIComponent(key)}`)
}
