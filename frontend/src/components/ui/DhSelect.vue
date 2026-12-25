<script setup lang="ts">
import DhIcon from './DhIcon.vue'
import type { SelectOption } from './types'

defineOptions({ inheritAttrs: false })

withDefaults(
  defineProps<{
    modelValue?: string | number | null
    options: SelectOption[]
    size?: 'sm' | 'md'
    placeholder?: string
    invalid?: boolean
    disabled?: boolean
  }>(),
  { size: 'md' }
)

const emit = defineEmits<{ (e: 'update:modelValue', value: string): void }>()

function onChange(event: Event): void {
  emit('update:modelValue', (event.target as HTMLSelectElement).value)
}
</script>

<template>
  <div class="dh-select-wrap">
    <select
      class="dh-input dh-select"
      :class="{ 'dh-input--sm': size === 'sm', 'is-invalid': invalid }"
      :value="modelValue === null || modelValue === undefined ? '' : String(modelValue)"
      :disabled="disabled"
      :aria-invalid="invalid || undefined"
      v-bind="$attrs"
      @change="onChange"
    >
      <option v-if="placeholder" value="" disabled>{{ placeholder }}</option>
      <option
        v-for="option in options"
        :key="option.value"
        :value="String(option.value)"
        :disabled="option.disabled"
      >
        {{ option.label }}
      </option>
    </select>
    <DhIcon name="chevron-down" :size="16" class="dh-select-wrap__icon" />
  </div>
</template>
