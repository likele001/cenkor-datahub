import { reactive } from 'vue'
import type { Component } from 'vue'
import type { Router } from 'vue-router'

import { http } from '@/api/http'
import { notify } from '@/stores/notify'

export interface PluginRoute {
  path: string
  name: string
  component: () => Promise<Component>
  meta: { title: string; permission: string }
}

export interface PluginMenu {
  path: string
  title: string
  permission: string
  order?: number
  extKey: string
}

export interface PluginContext {
  key: string
  version: string
  router: Router
  hasPermission: (code: string) => boolean
  registerRoute: (route: PluginRoute) => void
  registerMenu: (menu: Omit<PluginMenu, 'extKey'>) => void
  registerComponent: (name: string, component: Component) => void
}

/** 扩展注册的菜单与组件（宿主只读消费，扩展不得改宿主 store 结构） */
export const pluginMenus = reactive<PluginMenu[]>([])
export const pluginComponents = new Map<string, Component>()

const routeNames = new Set<string>()

export function createPluginContext(
  router: Router,
  hasPermission: (code: string) => boolean,
  key: string,
  version: string
): PluginContext {
  return {
    key,
    version,
    router,
    hasPermission,
    registerRoute(route) {
      if (routeNames.has(route.name)) return
      routeNames.add(route.name)
      const record = {
        path: route.path,
        name: route.name,
        component: route.component,
        meta: { title: route.meta.title, permission: route.meta.permission, extKey: key }
      }
      // 除大屏（/screen/...）外，所有扩展页面都挂在主布局（侧边栏/顶栏/通知）内；
      // 大屏保持顶层全屏，不套布局。
      if (route.path === '/screen' || route.path.startsWith('/screen/')) {
        router.addRoute(record)
      } else {
        router.addRoute('layout', record)
      }
    },
    registerMenu(menu) {
      if (pluginMenus.some((item) => item.path === menu.path)) return
      pluginMenus.push({ ...menu, extKey: key })
    },
    registerComponent(name, component) {
      pluginComponents.set(name, component)
    }
  }
}

interface ExtensionRow {
  key: string
  version: string
  status: string
}

/**
 * 启动时按 /api/v1/extensions/enabled 逐个加载 /.app-assets/<key>/plugin.js。
 * 失败只影响该扩展菜单，不阻断宿主启动（09 篇第 7 节降级约定）。
 * 注意：/extensions/enabled 对任意登录用户开放，只读用户也需要加载插件菜单与路由。
 */
let pluginLoadPromise: Promise<{ loaded: string[]; failed: { key: string; reason: string }[] }> | null =
  null

export function loadPlugins(
  router: Router,
  hasPermission: (code: string) => boolean
): Promise<{ loaded: string[]; failed: { key: string; reason: string }[] }> {
  if (!pluginLoadPromise) {
    pluginLoadPromise = doLoadPlugins(router, hasPermission).catch((error) => {
      pluginLoadPromise = null
      throw error
    })
  }
  return pluginLoadPromise
}

async function doLoadPlugins(
  router: Router,
  hasPermission: (code: string) => boolean
): Promise<{ loaded: string[]; failed: { key: string; reason: string }[] }> {
  const loaded: string[] = []
  const failed: { key: string; reason: string }[] = []

  let rows: ExtensionRow[] = []
  try {
    const result = await http.get<{ items: ExtensionRow[] }>('/extensions/enabled', undefined, true)
    rows = result.items ?? []
  } catch {
    // 扩展宿主未开启或网络异常时静默跳过
    return { loaded, failed }
  }

  for (const row of rows) {
    const url = `/.app-assets/${row.key}/plugin.js?v=${encodeURIComponent(row.version)}`
    try {
      const mod = (await import(/* @vite-ignore */ url)) as {
        default?: unknown
        register?: unknown
      }
      const register = (mod.default ?? mod.register) as
        | ((ctx: PluginContext) => void)
        | undefined
      if (typeof register !== 'function') {
        throw new Error('未导出 register(ctx)')
      }
      register(createPluginContext(router, hasPermission, row.key, row.version))
      loaded.push(row.key)
    } catch (error) {
      const reason = error instanceof Error ? error.message : String(error)
      failed.push({ key: row.key, reason })
      // 原始异常只进控制台与状态对象，界面统一友好文案，避免把 JS 报错直接抛给用户
      console.warn(`[plugin] ${row.key} 加载失败：${reason}`)
    }
  }
  if (failed.length > 0) {
    const keys = failed.map((item) => item.key).join('、')
    notify('error', `插件 ${keys} 加载失败，相关菜单已隐藏，请联系管理员`)
  }
  return { loaded, failed }
}
