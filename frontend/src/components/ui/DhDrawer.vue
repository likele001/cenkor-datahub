<script setup lang="ts">
import { ref, toRef, useId } from 'vue'

import DhIcon from './DhIcon.vue'
import { useOverlay } from './useOverlay'

const props = withDefaults(
  defineProps<{
    modelValue: boolean
    title?: string
    width?: 'default' | 'narrow'
    dismissible?: boolean
    loading?: boolean
  }>(),
  { width: 'default', dismissible: true, loading: false }
)

const emit = defineEmits<{
  (e: 'update:modelValue', value: boolean): void
  (e: 'close'): void
}>()

const uid = useId()
const panelEl = ref<HTMLElement | null>(null)

function close(): void {
  if (!props.dismissible || props.loading) return
  emit('update:modelValue', false)
  emit('close')
}

useOverlay(toRef(props, 'modelValue'), panelEl, {
  onClose: close,
  dismissible: () => props.dismissible && !props.loading
})
</script>

<template>
  <Teleport to="body">
    <div v-if="modelValue" class="dh-overlay-root">
      <div class="dh-modal-backdrop" aria-hidden="true" @click="close"></div>
      <aside
        ref="panelEl"
        class="dh-drawer"
        :class="{ 'dh-drawer--narrow': width === 'narrow' }"
        role="dialog"
        aria-modal="true"
        :aria-labelledby="title ? `dh-drawer-title-${uid}` : undefined"
        tabindex="-1"
      >
        <header class="dh-drawer__head">
          <h2 v-if="title" :id="`dh-drawer-title-${uid}`">{{ title }}</h2>
          <slot name="header" />
          <button
            v-if="dismissible"
            class="dh-icon-btn dh-drawer__close"
            type="button"
            aria-label="关闭"
            @click="close"
          >
            <DhIcon name="x" :size="18" />
          </button>
        </header>
        <div class="dh-drawer__body">
          <slot />
        </div>
        <footer v-if="$slots.footer" class="dh-drawer__foot">
          <slot name="footer" />
        </footer>
      </aside>
    </div>
  </Teleport>
</template>
