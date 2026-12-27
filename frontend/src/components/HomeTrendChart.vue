<script setup lang="ts">
import { computed, ref, useId } from 'vue'

interface TrendPoint {
  label: string
  value: number
}

const props = withDefaults(
  defineProps<{
    points: TrendPoint[]
    unit?: string
  }>(),
  { unit: '' }
)

const W = 760
const H = 240
const PAD = { left: 50, right: 18, top: 30, bottom: 34 }
const plotW = W - PAD.left - PAD.right
const plotH = H - PAD.top - PAD.bottom
const baseline = PAD.top + plotH

const activeIndex = ref<number | null>(null)
const gradId = `home-trend-${useId().replace(/[^a-zA-Z0-9_-]/g, '')}`

function niceCeil(value: number): number {
  if (!Number.isFinite(value) || value <= 0) return 10
  const exp = Math.floor(Math.log10(value))
  const base = 10 ** exp
  const n = value / base
  const step = n <= 1 ? 1 : n <= 2 ? 2 : n <= 2.5 ? 2.5 : n <= 5 ? 5 : 10
  return step * base
}

function formatNumber(value: number): string {
  return Number.isFinite(value) ? value.toLocaleString('zh-CN') : '—'
}

function formatTick(value: number): string {
  if (value >= 10000) {
    const w = value / 10000
    return `${Number.isInteger(w) ? w : w.toFixed(1)}万`
  }
  return Number.isInteger(value) ? String(value) : String(Math.round(value * 10) / 10)
}

function shortLabel(label: string): string {
  return /^\d{4}-\d{2}-\d{2}/.test(label) ? label.slice(5, 10) : label
}

/** 首尾数据点标签向内对齐，避免与 Y 轴刻度或右边界冲突 */
function valueLabelAnchor(index: number): 'start' | 'middle' | 'end' {
  if (coords.value.length <= 1) return 'middle'
  if (index === 0) return 'start'
  if (index === coords.value.length - 1) return 'end'
  return 'middle'
}

function valueLabelX(index: number, x: number): number {
  if (coords.value.length <= 1) return x
  if (index === 0) return x + 5
  if (index === coords.value.length - 1) return x - 4
  return x
}

const yMax = computed(() => niceCeil(Math.max(...props.points.map((p) => p.value), 0)))

const yTicks = computed(() =>
  [0, 1, 2, 3, 4].map((i) => {
    const value = (yMax.value * i) / 4
    return {
      value,
      label: formatTick(value),
      y: PAD.top + plotH - (i / 4) * plotH
    }
  })
)

const coords = computed(() => {
  const n = props.points.length
  return props.points.map((point, index) => {
    const x = n <= 1 ? PAD.left + plotW / 2 : PAD.left + (index * plotW) / (n - 1)
    const safe = Math.max(0, point.value)
    const y = PAD.top + plotH - (safe / yMax.value) * plotH
    return { ...point, index, x, y }
  })
})

function smoothSegments(pts: { x: number; y: number }[]): string {
  if (pts.length < 2) return ''
  let d = ''
  for (let i = 1; i < pts.length; i += 1) {
    const prev = pts[i - 1]!
    const cur = pts[i]!
    const mid = (prev.x + cur.x) / 2
    d += ` C${mid.toFixed(1)},${prev.y.toFixed(1)} ${mid.toFixed(1)},${cur.y.toFixed(1)} ${cur.x.toFixed(1)},${cur.y.toFixed(1)}`
  }
  return d
}

const linePath = computed(() => {
  const pts = coords.value
  if (!pts.length) return ''
  const first = pts[0]!
  return `M${first.x.toFixed(1)},${first.y.toFixed(1)}${smoothSegments(pts)}`
})

const areaPath = computed(() => {
  const pts = coords.value
  if (!pts.length) return ''
  const first = pts[0]!
  const last = pts[pts.length - 1]!
  return `M${first.x.toFixed(1)},${baseline.toFixed(1)} L${first.x.toFixed(1)},${first.y.toFixed(1)}${smoothSegments(pts)} L${last.x.toFixed(1)},${baseline.toFixed(1)} Z`
})

const xLabelIndices = computed(() => {
  const n = coords.value.length
  if (n <= 8) return coords.value.map((_, i) => i)
  const count = 6
  const indices = new Set<number>()
  for (let k = 0; k < count; k += 1) {
    indices.add(Math.round((k * (n - 1)) / (count - 1)))
  }
  return [...indices].sort((a, b) => a - b)
})

const active = computed(() => {
  const index = activeIndex.value
  return index === null ? null : (coords.value[index] ?? null)
})

const tooltip = computed(() => {
  const point = active.value
  if (!point) return null
  const half = 62
  const x = Math.min(Math.max(point.x, half + PAD.left / 2), W - half - 4)
  const valueText = `${formatNumber(point.value)}${props.unit ? ` ${props.unit}` : ''}`
  return { x, y: 4, width: half * 2, height: 40, title: point.label, value: valueText }
})
</script>

<template>
  <svg
    class="chart-svg"
    :viewBox="`0 0 ${W} ${H}`"
    preserveAspectRatio="xMidYMid meet"
    role="img"
    :aria-label="`趋势图：${points.map((p) => `${p.label} ${formatNumber(p.value)}${unit}`).join('，')}`"
  >
    <defs>
      <linearGradient :id="gradId" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0%" class="chart-area-start" />
        <stop offset="100%" class="chart-area-end" />
      </linearGradient>
    </defs>

    <g aria-hidden="true">
      <template v-for="tick in yTicks" :key="tick.value">
        <line
          :x1="PAD.left"
          :x2="W - PAD.right"
          :y1="tick.y"
          :y2="tick.y"
          class="chart-grid"
        />
        <text :x="PAD.left - 10" :y="tick.y + 4" text-anchor="end" class="chart-axis-text">
          {{ tick.label }}
        </text>
      </template>
      <line
        :x1="PAD.left"
        :x2="W - PAD.right"
        :y1="baseline"
        :y2="baseline"
        class="chart-axis-line"
      />

      <template v-for="i in xLabelIndices" :key="`x-${i}`">
        <text
          v-if="coords[i]"
          :x="coords[i]!.x"
          :y="H - 10"
          text-anchor="middle"
          class="chart-axis-text"
        >
          {{ shortLabel(coords[i]!.label) }}
        </text>
      </template>
    </g>

    <path v-if="areaPath" :d="areaPath" :fill="`url(#${gradId})`" aria-hidden="true" />
    <path v-if="linePath" :d="linePath" class="chart-line" aria-hidden="true" />

    <template v-if="active">
      <line
        :x1="active.x"
        :x2="active.x"
        :y1="active.y"
        :y2="baseline"
        class="chart-guide"
        aria-hidden="true"
      />
      <circle :cx="active.x" :cy="active.y" r="5.5" class="chart-point chart-point--active" aria-hidden="true" />
    </template>

    <g v-for="point in coords" :key="`${point.label}-${point.index}`">
      <text
        v-if="point.value > 0 && (coords.length <= 8 || point.index === coords.length - 1)"
        :x="valueLabelX(point.index, point.x)"
        :y="Math.max(point.y - 11, 12)"
        :text-anchor="valueLabelAnchor(point.index)"
        class="chart-value"
        aria-hidden="true"
      >
        {{ formatNumber(point.value) }}
      </text>
      <circle
        v-if="!active || active.index !== point.index"
        :cx="point.x"
        :cy="point.y"
        :r="point.index === coords.length - 1 ? 4 : 3.2"
        class="chart-point"
        :class="{ 'chart-point--last': point.index === coords.length - 1 }"
        aria-hidden="true"
      />
      <circle
        :cx="point.x"
        :cy="point.y"
        r="16"
        fill="transparent"
        class="chart-hit"
        tabindex="0"
        :aria-label="`${point.label}：${formatNumber(point.value)}${unit}`"
        @mouseenter="activeIndex = point.index"
        @mouseleave="activeIndex = null"
        @focus="activeIndex = point.index"
        @blur="activeIndex = null"
        @click="activeIndex = activeIndex === point.index ? null : point.index"
      >
        <title>{{ point.label }}：{{ formatNumber(point.value) }}{{ unit ? ` ${unit}` : '' }}</title>
      </circle>
    </g>

    <g v-if="tooltip" class="chart-tooltip" aria-hidden="true">
      <rect
        :x="tooltip.x - tooltip.width / 2"
        :y="tooltip.y"
        :width="tooltip.width"
        :height="tooltip.height"
        rx="7"
        class="chart-tooltip-bg"
      />
      <text :x="tooltip.x" :y="tooltip.y + 16" text-anchor="middle" class="chart-tooltip-title">
        {{ tooltip.title }}
      </text>
      <text :x="tooltip.x" :y="tooltip.y + 31" text-anchor="middle" class="chart-tooltip-value">
        {{ tooltip.value }}
      </text>
    </g>
  </svg>
</template>

<style scoped>
.chart-svg {
  display: block;
  width: 100%;
  height: auto;
  overflow: visible;
}

.chart-grid {
  stroke: var(--dh-color-border);
  stroke-width: 1;
  stroke-dasharray: 3 4;
}

.chart-axis-line {
  stroke: var(--dh-color-border-strong);
  stroke-width: 1;
}

.chart-axis-text {
  fill: var(--dh-color-text-muted);
  font-family: var(--dh-font-sans);
  font-size: 11px;
  font-variant-numeric: tabular-nums;
}

.chart-area-start {
  stop-color: var(--dh-viz-1);
  stop-opacity: 0.28;
}

.chart-area-end {
  stop-color: var(--dh-viz-1);
  stop-opacity: 0;
}

.chart-line {
  fill: none;
  stroke: var(--dh-viz-1);
  stroke-width: 2.5;
  stroke-linecap: round;
  stroke-linejoin: round;
}

.chart-point {
  fill: var(--dh-color-surface);
  stroke: var(--dh-viz-1);
  stroke-width: 2;
  transition: r 0.15s ease;
}

.chart-point--last {
  fill: var(--dh-viz-1);
  stroke: var(--dh-color-surface);
  stroke-width: 2.5;
}

.chart-point--active {
  fill: var(--dh-color-surface);
  stroke: var(--dh-viz-1);
  stroke-width: 2.5;
}

.chart-hit {
  cursor: pointer;
  outline: none;
}

.chart-hit:focus-visible {
  stroke: var(--dh-color-focus);
  stroke-width: 2;
}

.chart-value {
  fill: var(--dh-color-text-secondary);
  font-family: var(--dh-font-sans);
  font-size: 11px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}

.chart-guide {
  stroke: var(--dh-color-border-strong);
  stroke-width: 1;
  stroke-dasharray: 3 3;
}

.chart-tooltip-bg {
  fill: var(--dh-ink-900);
}

.chart-tooltip-title {
  fill: var(--dh-ink-text);
  font-family: var(--dh-font-sans);
  font-size: 10.5px;
}

.chart-tooltip-value {
  fill: var(--dh-white);
  font-family: var(--dh-font-sans);
  font-size: 12px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}
</style>