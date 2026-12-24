<script setup lang="ts">
import { RouterView } from 'vue-router'

import { dismiss, toasts } from '@/stores/notify'
</script>

<template>
  <RouterView />
  <div class="toast-stack">
    <div v-for="toast in toasts" :key="toast.id" class="toast" :class="`toast-${toast.type}`">
      <span class="toast-message">{{ toast.message }}</span>
      <code v-if="toast.traceId" class="trace" :title="`trace_id: ${toast.traceId}`">
        {{ toast.traceId }}
      </code>
      <button class="toast-close" type="button" @click="dismiss(toast.id)">×</button>
    </div>
  </div>
</template>
