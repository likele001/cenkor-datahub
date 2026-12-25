<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { RouterLink, RouterView, useRoute, useRouter } from 'vue-router'

import { fetchHealth } from '@/api/health'
import DhIcon from '@/components/ui/DhIcon.vue'
import { MENU_GROUPS, groupedMenus, resolveGroup, type MenuGroupItems, type MenuItem } from '@/menu'
import { loadPlugins } from '@/plugin'
import { useUiStore } from '@/stores/ui'
import { useUserStore } from '@/stores/user'

interface Crumb {
  label: string
  to?: string
}

const user = useUserStore()
const ui = useUiStore()
const route = useRoute()
const router = useRouter()

const version = ref('0.1.0')
const env = ref('')
const pluginsLoaded = ref(false)

const sidebarEl = ref<HTMLElement | null>(null)
const menuButtonEl = ref<HTMLButtonElement | null>(null)
const mainEl = ref<HTMLElement | null>(null)
const userMenuEl = ref<HTMLElement | null>(null)
const userButtonEl = ref<HTMLButtonElement | null>(null)
const userMenuOpen = ref(false)

const groups = computed<MenuGroupItems[]>(() => groupedMenus((code) => user.has(code)))
const flatMenus = computed<MenuItem[]>(() => groups.value.flatMap((group) => group.items))

/** 最长前缀匹配：/ai/models 只高亮「AI 模型与用量」，不会连带高亮 /ai */
const currentMenu = computed<MenuItem | null>(() => {
  const path = route.path
  let best: MenuItem | null = null
  for (const item of flatMenus.value) {
    const hit =
      item.path === '/' ? path === '/' : path === item.path || path.startsWith(`${item.path}/`)
    if (hit && (!best || item.path.length > best.path.length)) best = item
  }
  return best
})
const activePath = computed(() => currentMenu.value?.path ?? '')

const showEnv = computed(() => Boolean(env.value) && env.value !== 'prod')
const roles = computed<string[]>(() => user.profile?.roles ?? [])
const initials = computed(() => {
  const name = user.displayName.trim()
  return name ? Array.from(name)[0]!.toUpperCase() : '?'
})
const themeLabel = computed(() =>
  ui.theme === 'dark' ? '切换到浅色主题' : '切换到深色主题'
)
// 暗色仅宿主页生效：按钮原生提示 + 用户下拉说明双重声明（扩展页固定浅色）
const themeTitle = computed(
  () =>
    `${themeLabel.value}（深色主题仅作用于宿主页面，扩展页面保持浅色）`
)

const crumbs = computed<Crumb[]>(() => {
  const name = route.name as string | undefined
  const title = (route.meta.title as string | undefined) ?? ''
  switch (name) {
    case 'home':
      return [{ label: '首页概览' }]
    case 'source':
      return [{ label: '首页概览', to: '/' }, { label: '数据源' }]
    case 'source-detail':
      return [
        { label: '首页概览', to: '/' },
        { label: '数据源', to: '/source' },
        { label: String(route.params.key ?? '') }
      ]
    case 'users':
      return [{ label: '系统' }, { label: '用户与角色' }]
    case 'extension':
      return [{ label: '系统' }, { label: '扩展管理' }]
    case 'account':
      return [{ label: '账号设置' }]
    case 'about':
      return [{ label: '关于' }]
    case 'forbidden':
      return [{ label: '无访问权限' }]
    default:
      break
  }
  const extKey = route.meta.extKey as string | undefined
  if (extKey) {
    const groupKey = currentMenu.value?.group ?? resolveGroup({ path: route.path, extKey })
    const groupTitle = MENU_GROUPS.find((group) => group.key === groupKey)?.title
    return groupTitle ? [{ label: groupTitle }, { label: title }] : [{ label: title }]
  }
  return [{ label: title || 'Cenkor DataHub' }]
})

function skipToMain(event: MouseEvent): void {
  event.preventDefault()
  mainEl.value?.focus()
}

function openMobileNav(): void {
  ui.openMobileNav()
  void nextTick(() => {
    const first = sidebarEl.value?.querySelector<HTMLElement>('a[href], button:not([disabled])')
    first?.focus()
  })
}

function closeMobileNav(restoreFocus = false): void {
  if (!ui.mobileNavOpen) return
  ui.closeMobileNav()
  if (restoreFocus) {
    void nextTick(() => menuButtonEl.value?.focus())
  }
}

function trapDrawerFocus(event: KeyboardEvent): void {
  if (!ui.mobileNavOpen || event.key !== 'Tab' || !sidebarEl.value) return
  const focusables = Array.from(
    sidebarEl.value.querySelectorAll<HTMLElement>(
      'a[href], button:not([disabled]), [tabindex]:not([tabindex="-1"])'
    )
  ).filter((el) => el.offsetParent !== null)
  if (focusables.length === 0) return
  const first = focusables[0]!
  const last = focusables[focusables.length - 1]!
  const active = document.activeElement
  if (event.shiftKey && (active === first || active === sidebarEl.value)) {
    event.preventDefault()
    last.focus()
  } else if (!event.shiftKey && active === last) {
    event.preventDefault()
    first.focus()
  }
}

function toggleUserMenu(): void {
  userMenuOpen.value = !userMenuOpen.value
  if (userMenuOpen.value) {
    void nextTick(() => {
      const first = userMenuEl.value?.querySelector<HTMLElement>('[role="menuitem"]')
      first?.focus()
    })
  }
}

function closeUserMenu(restoreFocus = false): void {
  if (!userMenuOpen.value) return
  userMenuOpen.value = false
  if (restoreFocus) {
    void nextTick(() => userButtonEl.value?.focus())
  }
}

function onDocumentClick(event: MouseEvent): void {
  if (!userMenuOpen.value) return
  const target = event.target as Node | null
  if (target && userMenuEl.value && !userMenuEl.value.contains(target)) {
    userMenuOpen.value = false
  }
}

function onDocumentKeydown(event: KeyboardEvent): void {
  if (event.key !== 'Escape') return
  if (userMenuOpen.value) {
    event.preventDefault()
    closeUserMenu(true)
    return
  }
  if (ui.mobileNavOpen) {
    event.preventDefault()
    closeMobileNav(true)
  }
}

async function onLogout(): Promise<void> {
  userMenuOpen.value = false
  await user.logout()
  await router.replace({ name: 'login' })
}

watch(
  () => route.fullPath,
  () => {
    userMenuOpen.value = false
    if (ui.mobileNavOpen) ui.closeMobileNav()
  }
)

watch(
  () => ui.mobileNavOpen,
  (open) => {
    document.body.style.overflow = open ? 'hidden' : ''
  }
)

onMounted(async () => {
  document.addEventListener('click', onDocumentClick)
  document.addEventListener('keydown', onDocumentKeydown)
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

onBeforeUnmount(() => {
  document.removeEventListener('click', onDocumentClick)
  document.removeEventListener('keydown', onDocumentKeydown)
  document.body.style.overflow = ''
})
</script>

<template>
  <a class="dh-skip-link" href="#main-content" @click="skipToMain">跳到主内容</a>

  <div class="dh-app" :class="ui.sidebarCollapsed ? 'is-collapsed' : ''">
    <div
      v-if="ui.mobileNavOpen"
      class="dh-drawer-backdrop"
      aria-hidden="true"
      @click="closeMobileNav(true)"
    ></div>

    <aside
      id="dh-sidebar"
      ref="sidebarEl"
      class="dh-sidebar"
      :class="{ 'is-collapsed': ui.sidebarCollapsed, 'is-open': ui.mobileNavOpen }"
      aria-label="侧边导航"
      @keydown="trapDrawerFocus"
    >
      <div class="dh-brand">
        <RouterLink
          to="/"
          class="dh-brand__link"
          :title="ui.sidebarCollapsed ? 'Cenkor DataHub' : undefined"
          @click="closeMobileNav(false)"
        >
          <span class="brand-mark" aria-hidden="true">DH</span>
          <span class="dh-brand__text">
            <strong>Cenkor DataHub</strong>
            <small>制造业数据中台</small>
          </span>
        </RouterLink>
        <button
          class="dh-icon-btn dh-sidebar__close"
          type="button"
          aria-label="关闭导航"
          @click="closeMobileNav(true)"
        >
          <DhIcon name="x" :size="18" />
        </button>
      </div>

      <nav class="dh-nav" aria-label="主导航">
        <div v-for="group in groups" :key="group.key" class="dh-nav-group">
          <div :id="`dh-nav-group-${group.key}`" class="dh-nav-group__title">
            {{ group.title }}
          </div>
          <RouterLink
            v-for="item in group.items"
            :key="item.path"
            :to="item.path"
            class="dh-nav-item"
            :class="{ active: activePath === item.path }"
            :title="ui.sidebarCollapsed ? item.title : undefined"
            :aria-label="ui.sidebarCollapsed ? item.title : undefined"
            :aria-current="activePath === item.path ? 'page' : undefined"
            @click="closeMobileNav(false)"
          >
            <DhIcon :name="item.icon" :size="18" class="dh-nav-item__icon" />
            <span class="dh-nav-item__label">{{ item.title }}</span>
          </RouterLink>
        </div>
      </nav>

      <div class="dh-sidebar__foot">
        <RouterLink
          to="/about"
          class="dh-sidebar__version"
          :title="`版本 v${version}${env ? ` · ${env}` : ''}，查看关于`"
          @click="closeMobileNav(false)"
        >
          v{{ version }}<template v-if="env"> · {{ env }}</template>
        </RouterLink>
        <button
          class="dh-icon-btn dh-sidebar__collapse"
          type="button"
          :aria-label="ui.sidebarCollapsed ? '展开导航' : '折叠导航'"
          :aria-pressed="ui.sidebarCollapsed"
          :title="ui.sidebarCollapsed ? '展开导航' : '折叠导航'"
          @click="ui.toggleSidebar()"
        >
          <DhIcon name="chevron-left" :size="18" :class="{ 'is-flipped': ui.sidebarCollapsed }" />
        </button>
      </div>
    </aside>

    <div class="dh-main">
      <header class="dh-topbar">
        <button
          ref="menuButtonEl"
          class="dh-icon-btn dh-topbar__menu"
          type="button"
          aria-label="打开导航"
          :aria-expanded="ui.mobileNavOpen"
          aria-controls="dh-sidebar"
          @click="openMobileNav"
        >
          <DhIcon name="menu" :size="18" />
        </button>

        <nav class="dh-breadcrumb" aria-label="面包屑">
          <template v-for="(crumb, index) in crumbs" :key="`${crumb.label}-${index}`">
            <span v-if="index > 0" class="dh-breadcrumb__sep" aria-hidden="true">/</span>
            <RouterLink v-if="crumb.to" :to="crumb.to" class="dh-breadcrumb__link">
              {{ crumb.label }}
            </RouterLink>
            <span
              v-else
              class="dh-breadcrumb__current"
              :aria-current="index === crumbs.length - 1 ? 'page' : undefined"
            >
              {{ crumb.label }}
            </span>
          </template>
        </nav>

        <div class="dh-topbar__right">
          <span v-if="showEnv" class="dh-env-chip" :title="`当前运行环境：${env}`">{{ env }}</span>

          <button
            class="dh-icon-btn"
            type="button"
            :aria-label="themeLabel"
            :title="themeTitle"
            @click="ui.toggleTheme()"
          >
            <DhIcon :name="ui.theme === 'dark' ? 'sun' : 'moon'" :size="18" />
          </button>

          <div ref="userMenuEl" class="dh-user">
            <button
              ref="userButtonEl"
              class="dh-user__trigger"
              type="button"
              aria-haspopup="menu"
              :aria-expanded="userMenuOpen"
              :aria-label="`用户菜单：${user.displayName}`"
              @click="toggleUserMenu"
            >
              <span class="dh-user__avatar" aria-hidden="true">{{ initials }}</span>
              <span class="dh-user__name">{{ user.displayName }}</span>
              <DhIcon name="chevron-down" :size="16" class="dh-user__chevron" />
            </button>

            <div v-if="userMenuOpen" class="dh-dropdown" role="menu" aria-label="用户菜单">
              <div class="dh-dropdown__header">
                <strong>{{ user.displayName }}</strong>
                <span>{{ user.profile?.username }}</span>
              </div>
              <div v-if="roles.length > 0" class="dh-dropdown__roles">
                <span v-for="role in roles" :key="role" class="badge badge--neutral">{{ role }}</span>
              </div>
              <div class="dh-dropdown__hint">
                <DhIcon name="info" :size="12" />
                <span>深色主题仅作用于宿主页面，扩展页面保持浅色</span>
              </div>
              <div class="dh-dropdown__sep" role="separator"></div>
              <RouterLink
                to="/account"
                class="dh-dropdown__item"
                role="menuitem"
                @click="closeUserMenu(false)"
              >
                <DhIcon name="user" :size="16" />
                <span>账号设置</span>
              </RouterLink>
              <RouterLink
                to="/about"
                class="dh-dropdown__item"
                role="menuitem"
                @click="closeUserMenu(false)"
              >
                <DhIcon name="info" :size="16" />
                <span>关于</span>
              </RouterLink>
              <div class="dh-dropdown__sep" role="separator"></div>
              <button
                class="dh-dropdown__item dh-dropdown__item--danger"
                type="button"
                role="menuitem"
                @click="onLogout"
              >
                <DhIcon name="logout" :size="16" />
                <span>退出登录</span>
              </button>
            </div>
          </div>
        </div>
      </header>

      <main id="main-content" ref="mainEl" class="dh-content" tabindex="-1">
        <RouterView />
      </main>
    </div>
  </div>
</template>
