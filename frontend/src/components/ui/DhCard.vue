<script setup lang="ts">
defineProps<{
  compact?: boolean
  title?: string
  description?: string
}>()
</script>

<template>
  <section class="card dh-card" :class="{ 'dh-card--compact': compact }">
    <header v-if="$slots.header || title || $slots.actions" class="card-head dh-card__head">
      <div class="dh-card__titles">
        <slot name="header">
          <h2 v-if="title">{{ title }}</h2>
          <p v-if="description" class="dh-card__desc">{{ description }}</p>
        </slot>
      </div>
      <div v-if="$slots.actions" class="card-actions">
        <slot name="actions" />
      </div>
    </header>
    <slot />
    <footer v-if="$slots.footer" class="dh-card__foot">
      <slot name="footer" />
    </footer>
  </section>
</template>
