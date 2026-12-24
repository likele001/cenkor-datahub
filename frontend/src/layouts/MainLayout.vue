<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { RouterLink, RouterView, useRoute, useRouter } from 'vue-router'

import { fetchHealth } from '@/api/health'
import { visibleMenus } from '@/menu'
import { loadPlugins } from '@/plugin'
import { useUserStore } from '@/stores/user'

const user = useUserStore()
const route = useRoute()
const router = useRouter()

const version = ref('0.1.0')
const env = ref('')
const pluginsLoaded = ref(false)

const menus = computed(() => visibleMenus((code) => user.has(code)))
const pageTitle = computed(() => (route.meta.title as string | undefined) ?? 'Cenkor DataHub')

onMounted(async () => {
  try {
    const health = await fetchHealth()
    version.value = health.version
    env.value = health.env
  } catch {
    // 健康接口失败不影响页面使用
  }
  if (!pluginsLoaded.value) {
    pluginsLoaded.value = true
    await loadPlugins(router, (code) => user.has(code))
  }
})

async function onLogout(): Promise<void> {
  await user.logout()
  router.replace({ name: 'login' })
}
</script>

<template>
  <div class="app-shell">
    <aside class="sidebar">
      <div class="brand">
        <span class="brand-mark">DH</span>
        <span class="brand-text">
          <strong>Cenkor DataHub</strong>
          <small>制造业数据中台</small>
        </span>
      </div>
      <nav class="nav">
        <RouterLink
          v-for="item in menus"
          :key="item.path"
          :to="item.path"
          class="nav-item"
          active-class="active"
          :exact-active-class="item.path === '/' ? 'active' : undefined"
        >
          {{ item.title }}
        </RouterLink>
      </nav>
      <div class="sidebar-foot">
        <span>v{{ version }}<template v-if="env"> · {{ env }}</template></span>
        <span>{{ user.displayName }}</span>
      </div>
    </aside>

    <div class="main">
      <header class="topbar">
        <div class="crumb">{{ pageTitle }}</div>
        <div class="topbar-right">
          <span v-for="role in user.profile?.roles ?? []" :key="role" class="badge">{{ role }}</span>
          <span class="muted">{{ user.profile?.username }}</span>
          <button class="btn ghost" type="button" @click="router.push({ name: 'account' })">账号设置</button>
          <button class="btn ghost" type="button" @click="onLogout">退出</button>
        </div>
      </header>
      <main class="content">
        <RouterView />
      </main>
    </div>
  </div>
</template>
