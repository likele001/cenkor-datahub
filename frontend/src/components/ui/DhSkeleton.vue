<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'

const props = withDefaults(
  defineProps<{
    variant?: 'text' | 'card' | 'table'
    rows?: number
    width?: string
    height?: string
    /** 首屏 >300ms 才显示骨架，避免快速返回时闪烁；置 0 立即显示 */
    delay?: number
  }>(),
  { variant: 'text', rows: 3, delay: 300 }
)

const visible = ref(props.delay <= 0)
let timer: number | undefined

onMounted(() => {
  if (visible.value) return
  timer = window.setTimeout(() => {
    visible.value = true
  }, props.delay)
})

onBeforeUnmount(() => {
  if (timer) window.clearTimeout(timer)
})
</script>

<template>
  <div v-if="visible" class="dh-skel" :class="`dh-skel--${variant}`" aria-hidden="true">
    <template v-if="variant === 'text'">
      <span
        v-for="i in rows"
        :key="i"
        class="dh-skeleton"
        :style="{ width: i === rows ? '60%' : '100%', height: height ?? '12px' }"
      ></span>
    </template>
    <template v-else-if="variant === 'card'">
      <div class="dh-skel__card">
        <span class="dh-skeleton" style="width: 40%; height: 12px"></span>
        <span class="dh-skeleton" style="width: 64%; height: 28px"></span>
        <span class="dh-skeleton" style="width: 52%; height: 12px"></span>
      </div>
    </template>
    <template v-else>
      <span
        v-for="i in rows"
        :key="i"
        class="dh-skeleton dh-skel__row"
        :style="{ width: width ?? '100%', height: height ?? '16px' }"
      ></span>
    </template>
  </div>
</template>
