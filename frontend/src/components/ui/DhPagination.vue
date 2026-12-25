<script setup lang="ts">
import { computed } from 'vue'

import DhIcon from './DhIcon.vue'

const props = withDefaults(
  defineProps<{
    page: number
    pageSize: number
    total: number
    label?: string
  }>(),
  { label: '分页' }
)

const emit = defineEmits<{ (e: 'update:page', value: number): void }>()

const pages = computed(() => Math.max(1, Math.ceil(props.total / Math.max(1, props.pageSize))))
const canPrev = computed(() => props.page > 1)
const canNext = computed(() => props.page < pages.value)

function go(page: number): void {
  const next = Math.min(Math.max(1, page), pages.value)
  if (next !== props.page) emit('update:page', next)
}
</script>

<template>
  <div class="dh-pagination" role="navigation" :aria-label="label">
    <span class="dh-pagination__info">共 {{ total }} 条 · 第 {{ page }} / {{ pages }} 页</span>
    <div class="dh-pagination__actions">
      <button class="btn small" type="button" :disabled="!canPrev" @click="go(page - 1)">
        <DhIcon name="chevron-left" :size="14" />
        上一页
      </button>
      <button class="btn small" type="button" :disabled="!canNext" @click="go(page + 1)">
        下一页
        <DhIcon name="chevron-right" :size="14" />
      </button>
    </div>
  </div>
</template>
