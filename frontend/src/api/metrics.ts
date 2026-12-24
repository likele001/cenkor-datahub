import { http } from '@/api/http'

export interface MetricQueryBody {
  dimensions?: string[]
  filters?: { field: string; op: string; value: unknown }[]
  time_range?: { start: string; end: string }
  granularity?: string
  order_by?: { field: string; desc: boolean }[]
  limit?: number
  include_meta?: boolean
}

export interface MetricColumn {
  field: string
  type: string
  title: string
  unit?: string
}

export interface MetricQueryResult {
  metric: { key: string; name: string; unit: string }
  metric_version: number
  columns: MetricColumn[]
  rows: Record<string, unknown>[]
  row_count: number
  cached: boolean
  elapsed_ms: number
}

export function queryMetric(key: string, body: MetricQueryBody): Promise<MetricQueryResult> {
  return http.post<MetricQueryResult>(`/metrics/${encodeURIComponent(key)}/query`, body)
}
