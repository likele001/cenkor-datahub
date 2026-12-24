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
