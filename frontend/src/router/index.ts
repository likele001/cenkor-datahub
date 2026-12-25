import { createRouter, createWebHistory, type RouteRecordRaw } from 'vue-router'

import MainLayout from '@/layouts/MainLayout.vue'
import { loadPlugins } from '@/plugin'
import { useUserStore } from '@/stores/user'

const routes: RouteRecordRaw[] = [
  {
    path: '/login',
    name: 'login',
    component: () => import('@/pages/LoginPage.vue'),
    meta: { public: true, title: '登录' }
  },
  {
    path: '/',
    name: 'layout',
    component: MainLayout,
    children: [
      {
        path: '',
        name: 'home',
        component: () => import('@/pages/HomePage.vue'),
        meta: { title: '首页概览' }
      },
      {
        path: 'source',
        name: 'source',
        component: () => import('@/pages/SourceListPage.vue'),
        meta: { title: '数据源', permission: 'datahub:source:read' }
      },
      {
        path: 'source/:key',
        name: 'source-detail',
        component: () => import('@/pages/SourceDetailPage.vue'),
        meta: { title: '数据源详情', permission: 'datahub:source:read' }
      },
      {
        path: 'extension',
        name: 'extension',
        component: () => import('@/pages/ExtensionPage.vue'),
        meta: { title: '扩展管理', permission: 'datahub:extension:admin' }
      },
      {
        path: 'system/users',
        name: 'users',
        component: () => import('@/pages/UsersPage.vue'),
        meta: { title: '用户与角色', permission: 'datahub:admin' }
      },
      {
        path: 'account',
        name: 'account',
        component: () => import('@/pages/AccountPage.vue'),
        meta: { title: '账号设置' }
      },
      {
        path: 'about',
        name: 'about',
        component: () => import('@/pages/AboutPage.vue'),
        meta: { title: '关于' }
      },
      {
        path: '403',
        name: 'forbidden',
        component: () => import('@/pages/ForbiddenPage.vue'),
        meta: { title: '无权限' }
      }
    ]
  },
  {
    path: '/:pathMatch(.*)*',
    name: 'not-found',
    component: () => import('@/pages/NotFoundPage.vue'),
    meta: { public: true, title: '页面不存在' }
  }
]

// 组件示例页仅开发环境注册，生产构建不包含该路由与页面 chunk
if (import.meta.env.DEV) {
  routes.push({
    path: '/dev/ui',
    name: 'dev-ui',
    component: () => import('@/pages/dev/UiKitPage.vue'),
    meta: { public: true, title: 'UI 组件示例' }
  })
}

const router = createRouter({
  history: createWebHistory(),
  routes
})

let pluginRoutesReady = false

async function ensurePlugins(user: ReturnType<typeof useUserStore>): Promise<void> {
  if (pluginRoutesReady || !user.isLoggedIn) return
  pluginRoutesReady = true
  try {
    await loadPlugins(router, (code) => user.has(code))
  } catch {
    // 插件加载失败只降级菜单/路由，不阻断宿主导航
  }
}

router.beforeEach(async (to) => {
  document.title = to.meta.title ? `${to.meta.title} · Cenkor DataHub` : 'Cenkor DataHub'
  const user = useUserStore()

  // 直接打开/刷新插件路由（如 /screen/:key、/ext/...）时初始匹配到 not-found，
  // 先加载插件路由再重新解析，避免刷新后 404。
  if (to.name === 'not-found' && user.isLoggedIn) {
    if (!user.profile) {
      try {
        await user.fetchProfile()
      } catch {
        user.clear()
        return { name: 'login', query: { redirect: to.fullPath } }
      }
    }
    await ensurePlugins(user)
    const resolved = router.resolve(to.fullPath)
    if (resolved.name !== 'not-found') {
      return { path: to.fullPath, replace: true }
    }
  }

  if (to.meta.public) {
    if (to.name === 'login' && user.isLoggedIn) return { path: '/' }
    return true
  }

  if (!user.isLoggedIn) {
    return { name: 'login', query: { redirect: to.fullPath } }
  }

  if (!user.profile) {
    try {
      await user.fetchProfile()
    } catch {
      user.clear()
      return { name: 'login', query: { redirect: to.fullPath } }
    }
  }

  await ensurePlugins(user)

  const permission = to.meta.permission as string | undefined
  if (permission && !user.has(permission)) {
    return { name: 'forbidden', query: { from: to.fullPath } }
  }
  return true
})

export default router
