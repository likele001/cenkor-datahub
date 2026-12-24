import axios, { AxiosError, type AxiosRequestConfig } from 'axios'

import { notify } from '@/stores/notify'

export const TOKEN_KEY = 'datahub.token'

export interface ApiEnvelope<T> {
  code: number
  message: string
  data: T
  trace_id: string
}

export class ApiFailure extends Error {
  readonly status: number
  readonly error: string
  readonly traceId: string
  readonly details: Record<string, unknown>

  constructor(
    status: number,
    message: string,
    error: string,
    traceId: string,
    details: Record<string, unknown> = {}
  ) {
    super(message)
    this.name = 'ApiFailure'
    this.status = status
    this.error = error
    this.traceId = traceId
    this.details = details
  }
}

const instance = axios.create({ baseURL: '/api/v1', timeout: 20000 })

function newTraceId(): string {
  const raw =
    typeof crypto !== 'undefined' && 'randomUUID' in crypto
      ? crypto.randomUUID().replace(/-/g, '')
      : `${Date.now()}${Math.random()}`.replace(/\D/g, '')
  return raw.slice(0, 16)
}

instance.interceptors.request.use((config) => {
  const token = localStorage.getItem(TOKEN_KEY)
  if (token) config.headers.Authorization = `Bearer ${token}`
  if (!config.headers['X-Trace-Id']) config.headers['X-Trace-Id'] = newTraceId()
  return config
})

function toFailure(error: unknown): ApiFailure {
  const axiosError = error as AxiosError<{
    code?: number
    message?: string
    data?: Record<string, unknown>
    trace_id?: string
  }>
  const status = axiosError.response?.status ?? 0
  const body = axiosError.response?.data
  const message =
    body?.message || (status === 0 ? '网络异常：无法连接 API 服务' : `请求失败（HTTP ${status}）`)
  const details = (body?.data ?? {}) as Record<string, unknown>
  const failureCode = typeof details.error === 'string' ? details.error : ''
  return new ApiFailure(status, message, failureCode, body?.trace_id ?? '', details)
}

function handleAuthFailure(failure: ApiFailure): void {
  if (failure.status !== 401) return
  if (failure.error === 'UNAUTHORIZED' && localStorage.getItem(TOKEN_KEY)) {
    localStorage.removeItem(TOKEN_KEY)
    window.dispatchEvent(new Event('datahub:unauthorized'))
  }
}

async function send<T>(config: AxiosRequestConfig, silent: boolean): Promise<T> {
  try {
    const response = await instance.request<ApiEnvelope<T>>(config)
    return response.data.data
  } catch (error) {
    const failure = toFailure(error)
    handleAuthFailure(failure)
    if (!silent) notify('error', failure.message, failure.traceId)
    throw failure
  }
}

/** 保留原始状态码与响应包（用于 /health/deep 这类 503 仍带完整检查项的接口） */
async function rawGet<T>(url: string): Promise<{ status: number; body: ApiEnvelope<T> }> {
  const response = await instance.request<ApiEnvelope<T>>({
    url,
    method: 'GET',
    validateStatus: () => true
  })
  return { status: response.status, body: response.data }
}

export const http = {
  get: <T>(url: string, params?: Record<string, unknown>, silent = false) =>
    send<T>({ url, method: 'GET', params }, silent),
  post: <T>(url: string, data?: unknown, silent = false) =>
    send<T>({ url, method: 'POST', data }, silent),
  put: <T>(url: string, data?: unknown, silent = false) =>
    send<T>({ url, method: 'PUT', data }, silent),
  del: <T>(url: string, params?: Record<string, unknown>) =>
    send<T>({ url, method: 'DELETE', params }, false),
  rawGet
}
