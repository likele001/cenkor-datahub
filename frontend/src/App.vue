<script setup lang="ts">
import { computed } from 'vue'
import { RouterView, useRoute } from 'vue-router'

import { dismiss, toasts } from '@/stores/notify'
import { useUiStore } from '@/stores/ui'

// 在应用入口初始化 UI 偏好，登录页同样应用已保存/系统主题
useUiStore()

const route = useRoute()
// 闭源插件页为独立顶层路由（不经过 MainLayout），暗色仅宿主页支持：
// 插件路由容器固定 data-theme="light"，重新命中 tokens.css 的浅色块。
const isPluginPage = computed(() => Boolean(route.meta.extKey))
</script>

<template>
  <div class="dh-root" :data-theme="isPluginPage ? 'light' : undefined">
    <RouterView />
  </div>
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
