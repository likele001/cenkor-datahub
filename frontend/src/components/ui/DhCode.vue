<script setup lang="ts">
withDefaults(
  defineProps<{
    block?: boolean
    wrap?: boolean
  }>(),
  {}
)
</script>

<template>
  <pre v-if="block" class="dh-code dh-code--block" :class="{ 'dh-code--wrap': wrap }"><code><slot /></code></pre>
  <code v-else class="dh-code" :class="{ 'dh-code--wrap': wrap }"><slot /></code>
</template>
