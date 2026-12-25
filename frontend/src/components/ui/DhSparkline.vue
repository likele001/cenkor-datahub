<script setup lang="ts">
import { computed } from 'vue'

const props = withDefaults(
  defineProps<{
    values: number[]
    labels?: string[]
    type?: 'line' | 'bar'
    height?: number
    ariaLabel?: string
  }>(),
  { type: 'line', height: 56, ariaLabel: '趋势图' }
)

const W = 320
const H = 64
const PAD = 4

const points = computed(() => {
  const vals = props.values
  if (!vals.length) return []
  const min = Math.min(...vals)
  const max = Math.max(...vals)
  const span = max - min || 1
  const step = vals.length > 1 ? (W - PAD * 2) / (vals.length - 1) : 0
  return vals.map((value, index) => ({
    x: PAD + index * step,
    y: H - PAD - ((value - min) / span) * (H - PAD * 2),
    value
  }))
})

const linePoints = computed(() =>
  points.value.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(' ')
)

const areaPath = computed(() => {
  const pts = points.value
  if (pts.length < 2) return ''
  const first = pts[0]!
  const last = pts[pts.length - 1]!
  const line = pts.map((p) => `L${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(' ')
  return `M${first.x.toFixed(1)},${H - PAD} ${line} L${last.x.toFixed(1)},${H - PAD} Z`
})

const bars = computed(() => {
  const vals = props.values
  if (!vals.length) return []
  const max = Math.max(...vals, 1)
  const slot = (W - PAD * 2) / vals.length
  const width = Math.max(2, slot * 0.56)
  return vals.map((value, index) => {
    const h = Math.max(1, (value / max) * (H - PAD * 2))
    return {
      x: PAD + index * slot + (slot - width) / 2,
      y: H - PAD - h,
      w: width,
      h
    }
  })
})
</script>

<template>
  <svg
    class="dh-sparkline"
    :viewBox="`0 0 ${W} ${H}`"
    :style="{ height: `${height}px` }"
    preserveAspectRatio="none"
    role="img"
    :aria-label="ariaLabel"
  >
    <template v-if="type === 'line'">
      <path v-if="areaPath" :d="areaPath" class="dh-sparkline__area" />
      <polyline :points="linePoints" class="dh-sparkline__line" />
    </template>
    <template v-else>
      <rect
        v-for="(bar, index) in bars"
        :key="index"
        :x="bar.x"
        :y="bar.y"
        :width="bar.w"
        :height="bar.h"
        rx="1.5"
        class="dh-sparkline__bar"
      >
        <title>{{ labels?.[index] ?? `${index + 1}: ${values[index]}` }}</title>
      </rect>
    </template>
  </svg>
</template>
