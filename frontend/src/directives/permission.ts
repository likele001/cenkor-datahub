import type { Directive } from 'vue'

import { useUserStore } from '@/stores/user'

/** 按钮级权限：无权限直接不渲染（09 篇第 2 节约定，不是禁用） */
export const permissionDirective: Directive<HTMLElement, string> = {
  mounted(el, binding) {
    const code = binding.value
    if (code && !useUserStore().has(code)) {
      el.remove()
    }
  }
}
