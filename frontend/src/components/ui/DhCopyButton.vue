<script setup lang="ts">
import { onBeforeUnmount, ref } from 'vue'

import DhIcon from './DhIcon.vue'

const props = withDefaults(
  defineProps<{
    text: string
    label?: string
    size?: 'sm' | 'md'
  }>(),
  { label: '复制', size: 'sm' }
)

const copied = ref(false)
let timer: number | undefined

async function copy(): Promise<void> {
  try {
    await navigator.clipboard.writeText(props.text)
  } catch {
    // 非安全上下文或剪贴板被拒绝时退化为 execCommand
    const area = document.createElement('textarea')
    area.value = props.text
    area.setAttribute('readonly', '')
    area.style.position = 'fixed'
    area.style.opacity = '0'
    document.body.appendChild(area)
    area.select()
    try {
      document.execCommand('copy')
    } finally {
      area.remove()
    }
  }
  copied.value = true
  if (timer) window.clearTimeout(timer)
  timer = window.setTimeout(() => {
    copied.value = false
  }, 1200)
}

onBeforeUnmount(() => {
  if (timer) window.clearTimeout(timer)
})
</script>

<template>
  <button
    class="dh-icon-btn dh-copy-btn"
    :class="{ 'dh-icon-btn--sm': size === 'sm', 'is-copied': copied }"
    type="button"
    :aria-label="copied ? '已复制' : label"
    :title="copied ? '已复制' : label"
    @click="copy"
  >
    <DhIcon :name="copied ? 'check' : 'copy'" :size="14" />
  </button>
</template>
