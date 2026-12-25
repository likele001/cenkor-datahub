<script setup lang="ts">
import { useId } from 'vue'

withDefaults(
  defineProps<{
    text: string
    placement?: 'top' | 'bottom' | 'left' | 'right'
  }>(),
  { placement: 'top' }
)

const uid = useId()
</script>

<template>
  <span
    class="dh-tooltip-host"
    :class="`dh-tooltip-host--${placement}`"
    :aria-describedby="`dh-tip-${uid}`"
  >
    <slot />
    <span :id="`dh-tip-${uid}`" class="dh-tooltip-bubble" role="tooltip">{{ text }}</span>
  </span>
</template>
