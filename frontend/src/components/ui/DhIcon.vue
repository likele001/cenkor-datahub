<script setup lang="ts">
import { computed } from 'vue'

import { ICON_PATHS, type IconName } from './icons'

const props = withDefaults(
  defineProps<{
    name: IconName
    size?: number | string
    strokeWidth?: number
  }>(),
  { size: 18, strokeWidth: 1.75 }
)

const markup = computed(() => ICON_PATHS[props.name] ?? ICON_PATHS.plug)
</script>

<template>
  <svg
    class="dh-icon"
    :width="size"
    :height="size"
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    :stroke-width="strokeWidth"
    stroke-linecap="round"
    stroke-linejoin="round"
    aria-hidden="true"
    focusable="false"
    v-html="markup"
  />
</template>
