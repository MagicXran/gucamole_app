import { readonly, ref } from 'vue'

export type ToastTone = 'info' | 'success' | 'warning' | 'danger'

export interface ToastAction {
  label: string
  onClick: () => void | Promise<void>
}

export interface ToastItem {
  id: number
  title: string
  detail?: string
  tone: ToastTone
  durationMs: number
  action?: ToastAction
}

const DEFAULT_DURATION_MS = 4500
const MAX_TOASTS = 4

const toasts = ref<ToastItem[]>([])
const liveAnnouncement = ref('')
let nextToastId = 1
const timers = new Map<number, ReturnType<typeof setTimeout>>()

function clearTimer(id: number) {
  const existing = timers.get(id)
  if (existing) {
    clearTimeout(existing)
    timers.delete(id)
  }
}

function scheduleDismiss(id: number, durationMs: number) {
  clearTimer(id)
  if (durationMs <= 0) return
  timers.set(
    id,
    setTimeout(() => {
      dismissToast(id)
    }, durationMs),
  )
}

export function pushToast(options: {
  title: string
  detail?: string
  tone?: ToastTone
  durationMs?: number
  action?: ToastAction
}): number {
  const id = nextToastId++
  const item: ToastItem = {
    id,
    title: options.title,
    detail: options.detail,
    tone: options.tone ?? 'info',
    durationMs: options.durationMs ?? DEFAULT_DURATION_MS,
    action: options.action,
  }

  const next = [...toasts.value, item]
  while (next.length > MAX_TOASTS) {
    const removed = next.shift()
    if (removed) clearTimer(removed.id)
  }
  toasts.value = next

  const suffix = item.action ? '，包含快捷操作' : ''
  liveAnnouncement.value = `${item.title}${item.detail ? `：${item.detail}` : ''}${suffix}`
  scheduleDismiss(id, item.durationMs)
  return id
}

export function dismissToast(id: number) {
  clearTimer(id)
  toasts.value = toasts.value.filter((item) => item.id !== id)
}

export function pauseToastTimer(id: number) {
  clearTimer(id)
}

export function resumeToastTimer(id: number) {
  const item = toasts.value.find((entry) => entry.id === id)
  if (item && item.durationMs > 0) {
    scheduleDismiss(id, Math.min(item.durationMs, 2600))
  }
}

export function clearAllToasts() {
  for (const id of timers.keys()) {
    clearTimer(id)
  }
  toasts.value = []
  liveAnnouncement.value = ''
}

export function useToast() {
  return {
    toasts: readonly(toasts),
    liveAnnouncement: readonly(liveAnnouncement),
    pushToast,
    dismissToast,
    pauseToastTimer,
    resumeToastTimer,
    clearAllToasts,
  }
}
