<script setup lang="ts">
import DhIcon from './DhIcon.vue'
import type { IconName } from './icons'

withDefaults(
  defineProps<{
    icon: IconName
    /** 必填：作为 aria-label 与原生 title（无障碍名称） */
    label: string
    size?: 'sm' | 'md'
    variant?: 'ghost' | 'secondary'
    disabled?: boolean
    type?: 'button' | 'submit'
  }>(),
  { size: 'md', variant: 'ghost', type: 'button' }
)
</script>

<template>
  <button
    :type="type"
    class="dh-icon-btn"
    :class="{
      'dh-icon-btn--sm': size === 'sm',
      'dh-icon-btn--secondary': variant === 'secondary'
    }"
    :aria-label="label"
    :title="label"
    :disabled="disabled"
  >
    <DhIcon :name="icon" :size="size === 'sm' ? 16 : 18" />
  </button>
</template>
