<script setup lang="ts">
withDefaults(
  defineProps<{
    title?: string
    description?: string
  }>(),
  { title: '暂无数据' }
)
</script>

<template>
  <div class="dh-empty">
    <svg class="dh-empty__art" viewBox="0 0 120 88" fill="none" aria-hidden="true">
      <rect x="12" y="18" width="96" height="58" rx="8" stroke="currentColor" stroke-width="1.5" opacity="0.35" />
      <path d="M12 34h96" stroke="currentColor" stroke-width="1.5" opacity="0.35" />
      <circle cx="22" cy="26" r="2" fill="currentColor" opacity="0.5" />
      <circle cx="29" cy="26" r="2" fill="currentColor" opacity="0.5" />
      <path d="M30 50h22M30 60h38M64 50h26" stroke="currentColor" stroke-width="2" stroke-linecap="round" opacity="0.55" />
      <circle cx="88" cy="60" r="9" stroke="currentColor" stroke-width="1.5" opacity="0.45" />
      <path d="m94.5 66.5 6 6" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" opacity="0.45" />
    </svg>
    <p class="dh-empty__title">{{ title }}</p>
    <p v-if="description" class="dh-empty__desc">{{ description }}</p>
    <div v-if="$slots.default" class="dh-empty__action">
      <slot />
    </div>
  </div>
</template>
