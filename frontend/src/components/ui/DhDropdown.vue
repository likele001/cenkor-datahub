<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref } from 'vue'

import DhIcon from './DhIcon.vue'
import type { DropdownItem } from './types'

withDefaults(
  defineProps<{
    items: DropdownItem[]
    align?: 'left' | 'right'
    label?: string
  }>(),
  { align: 'right' }
)

const emit = defineEmits<{ (e: 'select', key: string): void }>()

const open = ref(false)
const rootEl = ref<HTMLElement | null>(null)
const triggerEl = ref<HTMLElement | null>(null)
const menuEl = ref<HTMLElement | null>(null)

function toggle(): void {
  open.value = !open.value
  if (open.value) void nextTick(() => focusItem(0))
}

function close(restoreFocus = false): void {
  if (!open.value) return
  open.value = false
  if (restoreFocus) {
    void nextTick(focusTrigger)
  }
}

function enabledItems(): HTMLElement[] {
  return Array.from(menuEl.value?.querySelectorAll<HTMLElement>('[role="menuitem"]:not([disabled])') ?? [])
}

function focusItem(index: number): void {
  const nodes = enabledItems()
  if (!nodes.length) return
  nodes[(index + nodes.length) % nodes.length]?.focus()
}

function onMenuKeydown(event: KeyboardEvent): void {
  const nodes = enabledItems()
  const current = nodes.indexOf(document.activeElement as HTMLElement)
  if (event.key === 'ArrowDown') {
    event.preventDefault()
    focusItem(current + 1)
  } else if (event.key === 'ArrowUp') {
    event.preventDefault()
    focusItem(current - 1)
  } else if (event.key === 'Home') {
    event.preventDefault()
    focusItem(0)
  } else if (event.key === 'End') {
    event.preventDefault()
    focusItem(nodes.length - 1)
  } else if (event.key === 'Escape') {
    event.preventDefault()
    close(true)
  } else if (event.key === 'Tab') {
    close(false)
  }
}

function focusTrigger(): void {
  const target =
    triggerEl.value?.querySelector<HTMLElement>('button, a, [tabindex]') ?? triggerEl.value
  target?.focus()
}

function onItemClick(item: DropdownItem): void {
  if (item.disabled) return
  open.value = false
  // 先归还焦点到触发按钮，再通知父级；这样后续弹出的确认框关闭后可把焦点还给触发按钮
  focusTrigger()
  emit('select', item.key)
}

function onDocClick(event: MouseEvent): void {
  if (!open.value) return
  const target = event.target as Node | null
  if (target && rootEl.value && !rootEl.value.contains(target)) close(false)
}

onMounted(() => document.addEventListener('click', onDocClick))
onBeforeUnmount(() => document.removeEventListener('click', onDocClick))
</script>

<template>
  <div ref="rootEl" class="dh-dropdown-root">
    <span
      ref="triggerEl"
      class="dh-dropdown__trigger"
      @click="toggle"
      @keydown.esc.stop="close(true)"
    >
      <slot name="trigger" :open="open" :toggle="toggle" />
    </span>
    <div
      v-if="open"
      ref="menuEl"
      class="dh-dropdown"
      :class="{ 'dh-dropdown--left': align === 'left' }"
      role="menu"
      :aria-label="label"
      @keydown="onMenuKeydown"
    >
      <template v-for="item in items" :key="item.key">
        <div v-if="item.separatorBefore" class="dh-dropdown__sep" role="separator"></div>
        <button
          class="dh-dropdown__item"
          :class="{ 'dh-dropdown__item--danger': item.danger }"
          type="button"
          role="menuitem"
          :disabled="item.disabled"
          @click="onItemClick(item)"
        >
          <DhIcon v-if="item.icon" :name="item.icon" :size="16" />
          <span>{{ item.label }}</span>
        </button>
      </template>
    </div>
  </div>
</template>
