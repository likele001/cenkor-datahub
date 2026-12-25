<script setup lang="ts">
withDefaults(
  defineProps<{
    /** 表头吸顶（配合 maxHeight 使用） */
    sticky?: boolean
    maxHeight?: string
    /** 提供 label 时容器成为可聚焦的滚动区域（role=region），便于键盘横向滚动 */
    label?: string
  }>(),
  {}
)
</script>

<template>
  <div
    class="dh-table-scroll table-scroll"
    :class="{ 'dh-table-scroll--sticky': sticky }"
    :style="maxHeight ? { maxHeight } : undefined"
    :role="label ? 'region' : undefined"
    :aria-label="label"
    :tabindex="label ? 0 : undefined"
  >
    <slot />
  </div>
</template>
