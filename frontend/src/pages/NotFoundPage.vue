<script setup lang="ts">
import { useRouter } from 'vue-router'

const router = useRouter()

function goBack(): void {
  if (window.history.length > 1) router.back()
  else void router.push('/')
}
</script>

<template>
  <div class="dh-status-page dh-status-page--standalone">
    <div class="dh-status-card">
      <div class="dh-status-brand">
        <span class="brand-mark" aria-hidden="true">DH</span>
        <strong>Cenkor DataHub</strong>
      </div>
      <div class="dh-status-code" aria-hidden="true">404</div>
      <h1>页面不存在</h1>
      <p class="dh-status-desc">请检查地址是否正确，或从左侧菜单重新进入所需页面。</p>
      <div class="dh-status-actions">
        <RouterLink to="/" class="btn primary">返回首页</RouterLink>
        <button class="btn" type="button" @click="goBack">返回上一页</button>
      </div>
    </div>
  </div>
</template>
