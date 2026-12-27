import { http } from '@/api/http'
import type { Paged, SourceItem } from '@/api/sources'

export interface MetricItem {
  key: string
  name: string
  business_domain: string
  metric_type: string
  unit: string
  status: string
  pack_key?: string
  current_version: number
  created_at: string | null
  updated_at: string | null
}

export interface DatasetItem {
  key: string
  name: string
  status: string
  refresh_mode: string
  refresh_cron?: string
  created_at: string | null
  updated_at: string | null
}

export interface DashboardItem {
  key: string
  name: string
  version?: number
  mode: string
  status: string
  created_at?: string | null
  updated_at: string | null
}

export interface QualityRuleItem {
  key: string
  name: string
  target_table?: string
  target_column?: string
  rule_type?: string
  severity: string
  enabled: boolean
  created_at: string | null
  updated_at: string | null
}

export interface AlertItem {
  key: string
  metric_key?: string
  enabled: boolean
  created_at?: string | null
  updated_at?: string | null
}

export interface ListResult<T> {
  items: T[]
  total?: number
}

/** 首页资产统计均为静默请求：无权限或接口失败时由页面按区块降级，不弹全局错误。 */
export function listHomeMetrics(): Promise<Paged<MetricItem>> {
  return http.get<Paged<MetricItem>>('/metrics', { page: 1, page_size: 200 }, true)
}

export function listHomeDatasets(): Promise<Paged<DatasetItem>> {
  return http.get<Paged<DatasetItem>>('/datasets', { page: 1, page_size: 100 }, true)
}

export function listHomeDashboards(): Promise<Paged<DashboardItem>> {
  return http.get<Paged<DashboardItem>>('/dashboards', { page: 1, page_size: 100 }, true)
}

export function listHomeQualityRules(): Promise<ListResult<QualityRuleItem>> {
  return http.get<ListResult<QualityRuleItem>>('/quality/rules', { page: 1, page_size: 100 }, true)
}

export function listHomeAlerts(): Promise<Paged<AlertItem>> {
  return http.get<Paged<AlertItem>>('/alerts', { page: 1, page_size: 100 }, true)
}

export function listHomeSources(): Promise<Paged<SourceItem>> {
  return http.get<Paged<SourceItem>>('/sources', { page: 1, page_size: 100 }, true)
}