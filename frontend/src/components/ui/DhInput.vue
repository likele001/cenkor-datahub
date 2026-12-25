<script setup lang="ts">
import { computed, ref } from 'vue'

import DhIcon from './DhIcon.vue'
import type { IconName } from './icons'

defineOptions({ inheritAttrs: false })

const props = withDefaults(
  defineProps<{
    modelValue?: string | number
    type?: string
    size?: 'sm' | 'md'
    icon?: IconName
    clearable?: boolean
    invalid?: boolean
    disabled?: boolean
    readonly?: boolean
    placeholder?: string
  }>(),
  { type: 'text', size: 'md' }
)

const emit = defineEmits<{
  (e: 'update:modelValue', value: string): void
  (e: 'clear'): void
}>()

const inputEl = ref<HTMLInputElement | null>(null)
const showClear = computed(
  () => Boolean(props.clearable) && !props.disabled && !props.readonly && String(props.modelValue ?? '') !== ''
)

function onInput(event: Event): void {
  emit('update:modelValue', (event.target as HTMLInputElement).value)
}

function clear(): void {
  emit('update:modelValue', '')
  emit('clear')
  inputEl.value?.focus()
}

defineExpose({ focus: () => inputEl.value?.focus() })
</script>

<template>
  <div class="dh-input-wrap">
    <DhIcon v-if="icon" :name="icon" :size="16" class="dh-input-wrap__icon" />
    <input
      ref="inputEl"
      class="dh-input"
      :class="{
        'dh-input--sm': size === 'sm',
        'dh-input--icon': Boolean(icon),
        'dh-input--with-action': clearable,
        'is-invalid': invalid
      }"
      :type="type"
      :value="modelValue"
      :placeholder="placeholder"
      :disabled="disabled"
      :readonly="readonly"
      :aria-invalid="invalid || undefined"
      v-bind="$attrs"
      @input="onInput"
    />
    <button
      v-if="showClear"
      class="dh-input-wrap__action"
      type="button"
      aria-label="清空"
      title="清空"
      @click="clear"
    >
      <DhIcon name="x" :size="14" />
    </button>
  </div>
</template>
