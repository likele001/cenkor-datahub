<script setup lang="ts">
defineOptions({ inheritAttrs: false })

withDefaults(
  defineProps<{
    modelValue?: string
    rows?: number
    size?: 'sm' | 'md'
    invalid?: boolean
    disabled?: boolean
    readonly?: boolean
    placeholder?: string
  }>(),
  { rows: 4, size: 'md' }
)

const emit = defineEmits<{ (e: 'update:modelValue', value: string): void }>()

function onInput(event: Event): void {
  emit('update:modelValue', (event.target as HTMLTextAreaElement).value)
}
</script>

<template>
  <textarea
    class="dh-input dh-textarea"
    :class="{ 'dh-input--sm': size === 'sm', 'is-invalid': invalid }"
    :value="modelValue"
    :rows="rows"
    :placeholder="placeholder"
    :disabled="disabled"
    :readonly="readonly"
    :aria-invalid="invalid || undefined"
    v-bind="$attrs"
    @input="onInput"
  ></textarea>
</template>
