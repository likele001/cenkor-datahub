import { reactive } from 'vue'

export type ToastType = 'info' | 'success' | 'error'

export interface Toast {
  id: number
  type: ToastType
  message: string
  traceId: string
}

export const toasts = reactive<Toast[]>([])

let seq = 0

export function notify(type: ToastType, message: string, traceId = ''): void {
  const id = ++seq
  toasts.push({ id, type, message, traceId })
  window.setTimeout(() => dismiss(id), type === 'error' ? 8000 : 4000)
}

export function dismiss(id: number): void {
  const index = toasts.findIndex((item) => item.id === id)
  if (index >= 0) toasts.splice(index, 1)
}
