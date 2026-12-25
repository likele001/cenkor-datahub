<script setup lang="ts">
import { computed, reactive, ref } from 'vue'
import { RouterView, useRoute } from 'vue-router'

import DhCopyButton from '@/components/ui/DhCopyButton.vue'
import DhIcon from '@/components/ui/DhIcon.vue'
import { dismiss, pause, resume, toasts } from '@/stores/notify'
import { useUiStore } from '@/stores/ui'

// 在应用入口初始化 UI 偏好，登录页同样应用已保存/系统主题
const ui = useUiStore()

const route = useRoute()
// 闭源插件页为独立顶层路由（不经过 MainLayout），暗色仅宿主页支持：
// 插件路由容器固定 data-theme="light"，重新命中 tokens.css 的浅色块。
const isPluginPage = computed(() => Boolean(route.meta.extKey))
// 暗色偏好下访问扩展页时给出一次性说明（仅当前页面会话内可关闭）
const themeNoteDismissed = ref(false)

const expandedTrace = reactive<Record<number, boolean>>({})

function toggleTrace(id: number): void {
  expandedTrace[id] = !expandedTrace[id]
}

function toastIcon(type: string): 'check' | 'alert' | 'info' {
  if (type === 'success') return 'check'
  if (type === 'error') return 'alert'
  return 'info'
}
</script>

<template>
  <div class="dh-root" :data-theme="isPluginPage ? 'light' : undefined">
    <RouterView />
    <div
      v-if="isPluginPage && ui.theme === 'dark' && !themeNoteDismissed"
      class="dh-theme-note"
      role="note"
    >
      <DhIcon name="info" :size="14" />
      <span>扩展页面暂不支持深色主题，已保持浅色显示</span>
      <button
        class="dh-theme-note__close"
        type="button"
        aria-label="关闭主题说明"
        @click="themeNoteDismissed = true"
      >
        <DhIcon name="x" :size="12" />
      </button>
    </div>
  </div>
  <div class="toast-stack" aria-live="polite" aria-atomic="false">
    <TransitionGroup name="toast">
      <div
        v-for="toast in toasts"
        :key="toast.id"
        class="toast"
        :class="`toast-${toast.type}`"
        role="status"
        @mouseenter="pause(toast.id)"
        @mouseleave="resume(toast.id)"
      >
        <DhIcon :name="toastIcon(toast.type)" :size="16" class="toast__icon" />
        <div class="toast__body">
          <span class="toast-message">{{ toast.message }}</span>
          <div v-if="toast.traceId" class="toast__trace">
            <button
              class="toast__trace-toggle"
              type="button"
              :aria-expanded="Boolean(expandedTrace[toast.id])"
              @click="toggleTrace(toast.id)"
            >
              <DhIcon :name="expandedTrace[toast.id] ? 'chevron-down' : 'chevron-right'" :size="12" />
              <span>详情</span>
            </button>
            <template v-if="expandedTrace[toast.id]">
              <code class="trace">{{ toast.traceId }}</code>
              <DhCopyButton :text="toast.traceId" label="复制 trace_id" />
            </template>
          </div>
        </div>
        <button class="toast-close" type="button" aria-label="关闭通知" @click="dismiss(toast.id)">
          <DhIcon name="x" :size="14" />
        </button>
        <span
          class="toast__bar"
          :style="{ animationDuration: `${toast.duration}ms` }"
          aria-hidden="true"
        ></span>
      </div>
    </TransitionGroup>
  </div>
</template>
