import { reactive } from 'vue'

export type ToastType = 'info' | 'success' | 'error'

export interface Toast {
  id: number
  type: ToastType
  message: string
  traceId: string
  duration: number
  /** 剩余显示时长（ms），hover 暂停时扣减 */
  remaining: number
}

const MAX_TOASTS = 3
const DURATION: Record<ToastType, number> = { success: 4000, info: 4000, error: 8000 }

export const toasts = reactive<Toast[]>([])

let seq = 0
const timers = new Map<number, number>()
const startedAt = new Map<number, number>()

function clearTimer(id: number): void {
  const handle = timers.get(id)
  if (handle !== undefined) {
    window.clearTimeout(handle)
    timers.delete(id)
  }
}

function schedule(id: number): void {
  const toast = toasts.find((item) => item.id === id)
  if (!toast || timers.has(id)) return
  startedAt.set(id, Date.now())
  timers.set(
    id,
    window.setTimeout(() => dismiss(id), toast.remaining)
  )
}

/** 新增一条通知：同屏最多 3 条（超出时移除最早的一条），error 8s、其余 4s */
export function notify(type: ToastType, message: string, traceId = ''): void {
  const id = ++seq
  const duration = DURATION[type] ?? 4000
  toasts.push({ id, type, message, traceId, duration, remaining: duration })
  while (toasts.length > MAX_TOASTS) {
    const oldest = toasts[0]
    if (!oldest) break
    dismiss(oldest.id)
  }
  schedule(id)
}

/** 关闭指定通知 */
export function dismiss(id: number): void {
  clearTimer(id)
  startedAt.delete(id)
  const index = toasts.findIndex((item) => item.id === id)
  if (index >= 0) toasts.splice(index, 1)
}

/** hover 暂停计时 */
export function pause(id: number): void {
  const toast = toasts.find((item) => item.id === id)
  if (!toast || !timers.has(id)) return
  clearTimer(id)
  const started = startedAt.get(id) ?? Date.now()
  toast.remaining = Math.max(0, toast.remaining - (Date.now() - started))
  startedAt.delete(id)
}

/** 离开后按剩余时长续计 */
export function resume(id: number): void {
  if (!toasts.some((item) => item.id === id)) return
  schedule(id)
}
