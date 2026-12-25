<script setup lang="ts">
import { computed } from 'vue'

import DhIcon from './DhIcon.vue'
import type { IconName } from './icons'

const props = withDefaults(
  defineProps<{
    variant?: 'primary' | 'secondary' | 'ghost' | 'subtle' | 'danger' | 'danger-solid'
    size?: 'sm' | 'md' | 'lg'
    icon?: IconName
    iconRight?: IconName
    loading?: boolean
    disabled?: boolean
    block?: boolean
    type?: 'button' | 'submit' | 'reset'
  }>(),
  { variant: 'secondary', size: 'md', type: 'button' }
)

const classes = computed(() => [
  props.variant !== 'secondary' ? props.variant : '',
  props.size === 'sm' ? 'small' : '',
  props.size === 'lg' ? 'large' : '',
  props.block ? 'block' : ''
])

const iconSize = computed(() => (props.size === 'sm' ? 14 : 16))
</script>

<template>
  <button
    :type="type"
    class="btn dh-btn"
    :class="classes"
    :disabled="disabled || loading"
    :aria-busy="loading || undefined"
  >
    <span v-if="loading" class="dh-spinner" aria-hidden="true"></span>
    <DhIcon v-else-if="icon" :name="icon" :size="iconSize" />
    <slot />
    <DhIcon v-if="iconRight && !loading" :name="iconRight" :size="iconSize" />
  </button>
</template>
