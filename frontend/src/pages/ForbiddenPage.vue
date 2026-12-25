<script setup lang="ts">
import { useRoute, useRouter } from 'vue-router'

const route = useRoute()
const router = useRouter()
const from = typeof route.query.from === 'string' ? route.query.from : ''

function goBack(): void {
  if (window.history.length > 1) router.back()
  else void router.push('/')
}
</script>

<template>
  <section class="dh-status-page">
    <div class="dh-status-card">
      <div class="dh-status-code" aria-hidden="true">403</div>
      <h1>无访问权限</h1>
      <p class="dh-status-desc">
        当前账号缺少该页面所需的权限<template v-if="from">（<code>{{ from }}</code>）</template>，请联系管理员在「用户与角色」中调整角色授权。
      </p>
      <div class="dh-status-actions">
        <RouterLink to="/" class="btn primary">返回首页</RouterLink>
        <button class="btn" type="button" @click="goBack">返回上一页</button>
      </div>
    </div>
  </section>
</template>
