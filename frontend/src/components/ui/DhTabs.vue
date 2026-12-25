<script setup lang="ts">
import { nextTick, ref } from 'vue'

import type { TabItem } from './types'

const props = defineProps<{
  modelValue: string
  tabs: TabItem[]
  ariaLabel?: string
  idPrefix?: string
}>()

const emit = defineEmits<{ (e: 'update:modelValue', value: string): void }>()

const listEl = ref<HTMLElement | null>(null)

function select(tab: TabItem): void {
  if (tab.disabled || tab.key === props.modelValue) return
  emit('update:modelValue', tab.key)
}

function onKeydown(event: KeyboardEvent, index: number): void {
  if (!['ArrowRight', 'ArrowLeft', 'Home', 'End'].includes(event.key)) return
  event.preventDefault()
  const total = props.tabs.length
  let next = index
  for (let step = 0; step < total; step += 1) {
    if (event.key === 'ArrowRight') next = (next + 1) % total
    else if (event.key === 'ArrowLeft') next = (next - 1 + total) % total
    else if (event.key === 'Home') next = 0
    else next = total - 1
    const candidate = props.tabs[next]
    if (candidate && !candidate.disabled) break
  }
  const target = props.tabs[next]
  if (!target || target.disabled) return
  emit('update:modelValue', target.key)
  void nextTick(() => {
    listEl.value?.querySelectorAll<HTMLElement>('[role="tab"]')[next]?.focus()
  })
}
</script>

<template>
  <div ref="listEl" class="dh-tabs" role="tablist" :aria-label="ariaLabel">
    <button
      v-for="(tab, index) in tabs"
      :id="idPrefix ? `${idPrefix}-tab-${tab.key}` : undefined"
      :key="tab.key"
      type="button"
      role="tab"
      class="dh-tab"
      :class="{ active: tab.key === modelValue }"
      :aria-selected="tab.key === modelValue"
      :aria-controls="idPrefix ? `${idPrefix}-panel-${tab.key}` : undefined"
      :tabindex="tab.key === modelValue ? 0 : -1"
      :disabled="tab.disabled"
      @click="select(tab)"
      @keydown="onKeydown($event, index)"
    >
      <span>{{ tab.label }}</span>
      <span v-if="tab.count !== undefined" class="dh-tab__count">{{ tab.count }}</span>
    </button>
  </div>
</template>
