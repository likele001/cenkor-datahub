import { pluginMenus, type PluginMenu } from '@/plugin'

export interface MenuItem {
  path: string
  title: string
  permission?: string
  order: number
}

/** 开源核心菜单（09 篇第 2 节 P0 页面）；扩展菜单由 plugin.registerMenu 注入 */
export const coreMenus: MenuItem[] = [
  { path: '/', title: '首页概览', order: 0 },
  { path: '/source', title: '数据源', permission: 'datahub:source:read', order: 10 },
  { path: '/extension', title: '扩展管理', permission: 'datahub:extension:admin', order: 20 },
  { path: '/system/users', title: '用户与角色', permission: 'datahub:admin', order: 90 },
  { path: '/about', title: '关于', order: 95 }
]

export function visibleMenus(has: (code: string) => boolean): MenuItem[] {
  const core = coreMenus.filter((item) => !item.permission || has(item.permission))
  const ext = pluginMenus
    .filter((item: PluginMenu) => !item.permission || has(item.permission))
    .map((item, index) => ({
      path: item.path,
      title: item.title,
      permission: item.permission,
      order: 100 + (item.order ?? index)
    }))
  return [...core, ...ext].sort((a, b) => a.order - b.order)
}
