<script setup lang="ts">
import { useRoute } from 'vue-router'

const route = useRoute()
const from = typeof route.query.from === 'string' ? route.query.from : ''
</script>

<template>
  <section class="page">
    <div class="card center-card">
      <h2>403 · 无访问权限</h2>
      <p class="muted">
        当前账号缺少该页面所需的权限码<template v-if="from">（{{ from }}）</template>，
        请联系管理员在「用户与角色」中调整角色授权。
      </p>
      <RouterLink to="/" class="btn primary">返回首页</RouterLink>
    </div>
  </section>
</template>
