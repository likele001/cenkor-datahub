<script setup lang="ts">
import DhButton from './DhButton.vue'
import DhModal from './DhModal.vue'

withDefaults(
  defineProps<{
    modelValue: boolean
    title?: string
    message?: string
    confirmText?: string
    cancelText?: string
    danger?: boolean
    loading?: boolean
  }>(),
  {
    title: '确认操作',
    confirmText: '确认',
    cancelText: '取消',
    danger: false,
    loading: false
  }
)

const emit = defineEmits<{
  (e: 'update:modelValue', value: boolean): void
  (e: 'confirm'): void
}>()

function cancel(): void {
  emit('update:modelValue', false)
}
</script>

<template>
  <DhModal
    :model-value="modelValue"
    :title="title"
    :dismissible="!loading"
    :close-on-backdrop="false"
    @update:model-value="emit('update:modelValue', $event)"
  >
    <p class="dh-confirm__msg">
      <slot>{{ message }}</slot>
    </p>
    <template #footer>
      <DhButton :disabled="loading" @click="cancel">{{ cancelText }}</DhButton>
      <DhButton
        :variant="danger ? 'danger-solid' : 'primary'"
        :loading="loading"
        @click="emit('confirm')"
      >
        {{ confirmText }}
      </DhButton>
    </template>
  </DhModal>
</template>
