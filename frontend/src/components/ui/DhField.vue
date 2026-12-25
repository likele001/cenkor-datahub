<script setup lang="ts">
import { computed, useId } from 'vue'

const props = defineProps<{
  label: string
  hint?: string
  error?: string
  required?: boolean
  id?: string
}>()

const uid = useId()
const fieldId = computed(() => props.id ?? `dh-field-${uid}`)
const describedBy = computed(() => {
  const ids: string[] = []
  if (props.hint) ids.push(`${fieldId.value}-hint`)
  if (props.error) ids.push(`${fieldId.value}-error`)
  return ids.join(' ') || undefined
})
</script>

<template>
  <div class="dh-field" :class="{ 'has-error': Boolean(error) }">
    <label :for="fieldId">
      {{ label }}
      <span v-if="required" class="dh-field__req" aria-hidden="true">*</span>
      <span v-if="required" class="dh-sr-only">（必填）</span>
    </label>
    <slot :id="fieldId" :describedBy="describedBy" :invalid="Boolean(error)" />
    <p v-if="error" :id="`${fieldId}-error`" class="dh-field__error" role="alert">{{ error }}</p>
    <p v-else-if="hint" :id="`${fieldId}-hint`" class="dh-field__hint">{{ hint }}</p>
  </div>
</template>
