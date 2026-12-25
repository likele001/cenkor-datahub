<script setup lang="ts">
withDefaults(
  defineProps<{
    label: string
    value: string | number
    foot?: string
    trend?: { text: string; direction: 'up' | 'down' | 'flat' }
    /** 0–100，提供时显示进度条 */
    progress?: number
  }>(),
  {}
)
</script>

<template>
  <div class="stat-card dh-kpi">
    <div class="stat-label dh-kpi__label">
      <slot name="label">{{ label }}</slot>
    </div>
    <div class="dh-kpi__value-row">
      <span class="stat-value">{{ value }}</span>
      <span v-if="trend" class="dh-kpi__trend" :class="`dh-kpi__trend--${trend.direction}`">
        {{ trend.text }}
      </span>
    </div>
    <div
      v-if="typeof progress === 'number'"
      class="dh-kpi__progress"
      role="progressbar"
      :aria-valuenow="Math.max(0, Math.min(100, Math.round(progress)))"
      aria-valuemin="0"
      aria-valuemax="100"
    >
      <span :style="{ width: `${Math.max(0, Math.min(100, progress))}%` }"></span>
    </div>
    <div v-if="foot || $slots.default" class="stat-foot">
      <slot>{{ foot }}</slot>
    </div>
  </div>
</template>
