<script setup lang="ts">
import type { BadgeTone } from './types'

withDefaults(
  defineProps<{
    tone?: BadgeTone
    /** 色点模式：更紧凑，用于表格/列表中的状态列 */
    dot?: boolean
  }>(),
  { tone: 'neutral' }
)
</script>

<template>
  <span class="dh-status" :class="[`dh-status--${tone}`, { 'dh-status--dot': dot }]">
    <span v-if="dot" class="dh-status__dot" aria-hidden="true"></span>
    <slot />
  </span>
</template>
