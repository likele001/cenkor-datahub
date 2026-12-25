<script setup lang="ts">
import { ref, toRef, useId } from 'vue'

import DhIcon from './DhIcon.vue'
import { useOverlay } from './useOverlay'

const props = withDefaults(
  defineProps<{
    modelValue: boolean
    title?: string
    size?: 'md' | 'lg'
    dismissible?: boolean
    closeOnBackdrop?: boolean
  }>(),
  { size: 'md', dismissible: true, closeOnBackdrop: true }
)

const emit = defineEmits<{
  (e: 'update:modelValue', value: boolean): void
  (e: 'close'): void
}>()

const uid = useId()
const panelEl = ref<HTMLElement | null>(null)

function close(): void {
  if (!props.dismissible) return
  emit('update:modelValue', false)
  emit('close')
}

function onBackdrop(): void {
  if (props.closeOnBackdrop) close()
}

useOverlay(toRef(props, 'modelValue'), panelEl, {
  onClose: close,
  dismissible: () => props.dismissible
})
</script>

<template>
  <Teleport to="body">
    <div v-if="modelValue" class="dh-overlay-root">
      <div class="dh-modal-backdrop" aria-hidden="true" @click="onBackdrop"></div>
      <div
        ref="panelEl"
        class="dh-modal"
        :class="{ 'dh-modal--lg': size === 'lg' }"
        role="dialog"
        aria-modal="true"
        :aria-labelledby="title ? `dh-modal-title-${uid}` : undefined"
        tabindex="-1"
      >
        <header class="dh-modal__head">
          <h2 v-if="title" :id="`dh-modal-title-${uid}`">{{ title }}</h2>
          <slot name="header" />
          <button
            v-if="dismissible"
            class="dh-icon-btn dh-modal__close"
            type="button"
            aria-label="关闭"
            @click="close"
          >
            <DhIcon name="x" :size="18" />
          </button>
        </header>
        <div class="dh-modal__body">
          <slot />
        </div>
        <footer v-if="$slots.footer" class="dh-modal__foot">
          <slot name="footer" />
        </footer>
      </div>
    </div>
  </Teleport>
</template>
