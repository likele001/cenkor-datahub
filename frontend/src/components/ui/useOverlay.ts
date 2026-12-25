import { nextTick, onBeforeUnmount, watch, type Ref } from 'vue'

const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'

interface OverlayOptions {
  /** Esc 或遮罩触发关闭时调用 */
  onClose: () => void
  /** 返回 false 时忽略 Esc（如 loading 中不可关闭） */
  dismissible: () => boolean
}

/**
 * 弹层通用行为：焦点圈定（Tab 循环）、Esc 关闭、打开时聚焦、
 * 关闭后焦点归还触发元素、锁定 body 滚动。
 */
export function useOverlay(
  open: Ref<boolean>,
  container: Ref<HTMLElement | null>,
  options: OverlayOptions
): void {
  let lastActive: HTMLElement | null = null

  function focusables(): HTMLElement[] {
    if (!container.value) return []
    return Array.from(container.value.querySelectorAll<HTMLElement>(FOCUSABLE)).filter(
      (el) => el.offsetParent !== null || el === document.activeElement
    )
  }

  function onKeydown(event: KeyboardEvent): void {
    if (!open.value) return
    if (event.key === 'Escape') {
      if (!options.dismissible()) return
      event.preventDefault()
      options.onClose()
      return
    }
    if (event.key !== 'Tab') return
    const list = focusables()
    if (list.length === 0) {
      event.preventDefault()
      container.value?.focus()
      return
    }
    const first = list[0]!
    const last = list[list.length - 1]!
    const active = document.activeElement
    if (event.shiftKey && (active === first || active === container.value)) {
      event.preventDefault()
      last.focus()
    } else if (!event.shiftKey && active === last) {
      event.preventDefault()
      first.focus()
    }
  }

  function activate(): void {
    if (typeof document === 'undefined') return
    lastActive = document.activeElement instanceof HTMLElement ? document.activeElement : null
    document.body.style.overflow = 'hidden'
    document.addEventListener('keydown', onKeydown, true)
    void nextTick(() => {
      const preferred = container.value?.querySelector<HTMLElement>('[autofocus], [data-autofocus]')
      const target = preferred ?? focusables()[0] ?? container.value
      target?.focus()
    })
  }

  function deactivate(restoreFocus: boolean): void {
    if (typeof document === 'undefined') return
    document.body.style.overflow = ''
    document.removeEventListener('keydown', onKeydown, true)
    if (restoreFocus && lastActive && document.contains(lastActive)) lastActive.focus()
    lastActive = null
  }

  watch(open, (value) => {
    if (value) activate()
    else deactivate(true)
  })

  onBeforeUnmount(() => {
    if (open.value) deactivate(false)
  })
}
