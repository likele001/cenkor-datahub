import { http, type ApiEnvelope } from '@/api/http'

export interface DeepCheck {
  ok: boolean
  detail: string
}

export interface DeepData {
  version: string
  checks: Record<string, DeepCheck>
  all_ok: boolean
}

export interface HealthData {
  status: string
  version: string
  uptime_seconds: number
  env: string
}

export function fetchHealth(): Promise<HealthData> {
  return http.get<HealthData>('/health', undefined, true)
}

/** /health/deep 在任一检查失败时返回 503，但响应包仍完整，故用 rawGet */
export function fetchDeep(): Promise<{ status: number; body: ApiEnvelope<DeepData> }> {
  return http.rawGet<DeepData>('/health/deep')
}
