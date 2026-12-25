import { resolveIcon, type IconName } from '@/components/ui/icons'
import { pluginMenus, type PluginMenu } from '@/plugin'

export interface MenuItem {
  path: string
  title: string
  permission?: string
  order: number
  icon: IconName
  group: string
  extKey?: string
}

export interface MenuGroup {
  key: string
  title: string
}

export interface MenuGroupItems extends MenuGroup {
  items: MenuItem[]
}

/**
 * 菜单分组（顺序固定，Phase 2 与产品确认的推荐分组）：
 * 工作台 → 数据资产 → 治理 → 智能应用 → 企业 → 系统 → 扩展应用（兜底）
 */
export const MENU_GROUPS: MenuGroup[] = [
  { key: 'workbench', title: '工作台' },
  { key: 'assets', title: '数据资产' },
  { key: 'governance', title: '治理' },
  { key: 'smart', title: '智能应用' },
  { key: 'enterprise', title: '企业' },
  { key: 'system', title: '系统' },
  { key: 'ext', title: '扩展应用' }
]

/**
 * 开源核心菜单（仅开源仓自身的 4 个页面；`关于` 已移至侧栏底部版本区与用户下拉）。
 * 所有 `/ext/*`、`/ai*`、`/events`、`/exports`、`/enterprise` 等 14 项由闭源扩展在
 * registerMenu 时注入，扩展停用/加载失败时菜单随之消失，不在此硬编码。
 */
export const coreMenus: MenuItem[] = [
  { path: '/', title: '首页概览', order: 0, icon: 'home', group: 'workbench', extKey: 'core' },
  {
    path: '/source',
    title: '数据源',
    permission: 'datahub:source:read',
    order: 10,
    icon: 'database',
    group: 'workbench',
    extKey: 'core'
  },
  {
    path: '/extension',
    title: '扩展管理',
    permission: 'datahub:extension:admin',
    order: 20,
    icon: 'layers',
    group: 'system',
    extKey: 'core'
  },
  {
    path: '/system/users',
    title: '用户与角色',
    permission: 'datahub:admin',
    order: 90,
    icon: 'users',
    group: 'system',
    extKey: 'core'
  }
]

const PATH_GROUPS: Record<string, string> = {
  '/': 'workbench',
  '/source': 'workbench',
  '/ext/metric-engine/metric': 'workbench',
  '/ext/metric-engine/dataset': 'assets',
  '/ext/governance/catalog': 'assets',
  '/ext/governance/lineage': 'assets',
  '/ext/manufacturing-metrics/pack': 'assets',
  '/ext/dashboard-studio/studio': 'assets',
  '/ext/governance/quality': 'governance',
  '/ext/dashboard-studio/alert': 'governance',
  '/events': 'governance',
  '/ai': 'smart',
  '/ai/models': 'smart',
  '/ext/data-service': 'smart',
  '/exports': 'smart',
  '/enterprise': 'enterprise',
  '/extension': 'system',
  '/system/users': 'system'
}

/** 插件未命中 PATH_GROUPS 时按 extKey 回退；未知插件落入末尾「扩展应用」 */
const EXT_GROUPS: Record<string, string> = {
  core: 'workbench',
  'metric-engine': 'assets',
  governance: 'assets',
  'dashboard-studio': 'assets',
  'manufacturing-metrics': 'assets',
  'ai-query': 'smart',
  'data-service': 'smart',
  enterprise: 'enterprise'
}

/** 分组内固定排序（保证不随插件加载时序/注册顺序漂移） */
const GROUP_ORDER: Record<string, string[]> = {
  workbench: ['/', '/source', '/ext/metric-engine/metric'],
  assets: [
    '/ext/metric-engine/dataset',
    '/ext/governance/catalog',
    '/ext/governance/lineage',
    '/ext/manufacturing-metrics/pack',
    '/ext/dashboard-studio/studio'
  ],
  governance: ['/ext/governance/quality', '/ext/dashboard-studio/alert', '/events'],
  smart: ['/ai', '/ai/models', '/ext/data-service', '/exports'],
  enterprise: ['/enterprise'],
  system: ['/extension', '/system/users']
}

export function resolveGroup(item: { path: string; extKey?: string }): string {
  if (PATH_GROUPS[item.path]) return PATH_GROUPS[item.path]
  if (item.extKey && EXT_GROUPS[item.extKey]) return EXT_GROUPS[item.extKey]
  return 'ext'
}

function orderInGroup(group: string, path: string, fallback: number): number {
  const list = GROUP_ORDER[group]
  if (!list) return 1000 + fallback
  const index = list.indexOf(path)
  return index === -1 ? 500 + fallback : index
}

/** 归一化标题用于去重（去掉首尾空白、压缩空白、忽略大小写） */
function normalizeTitle(title: string): string {
  return title.trim().replace(/\s+/g, ' ').toLowerCase()
}

let warned = false

/**
 * 当前用户可见的扁平菜单（按分组顺序 + 组内固定顺序），供旧调用方与测试使用；
 * 去重规则：path 相同只保留首个；标题相同只保留排在前面的一个并 console.warn。
 */
export function visibleMenus(has: (code: string) => boolean): MenuItem[] {
  const fromCore: MenuItem[] = coreMenus
    .filter((item) => !item.permission || has(item.permission))
    .map((item) => ({ ...item, icon: item.icon ?? resolveIcon(item.path, item.extKey ?? 'core') }))

  const fromPlugins: MenuItem[] = pluginMenus
    .filter((item: PluginMenu) => !item.permission || has(item.permission))
    .map((item, index) => {
      const group = resolveGroup({ path: item.path, extKey: item.extKey })
      return {
        path: item.path,
        title: item.title,
        permission: item.permission,
        order: 100 + (item.order ?? index),
        icon: resolveIcon(item.path, item.extKey),
        group,
        extKey: item.extKey
      }
    })

  const groupRank = new Map(MENU_GROUPS.map((group, index) => [group.key, index]))
  const merged = [...fromCore, ...fromPlugins].sort((a, b) => {
    const ga = groupRank.get(a.group) ?? MENU_GROUPS.length
    const gb = groupRank.get(b.group) ?? MENU_GROUPS.length
    if (ga !== gb) return ga - gb
    const oa = orderInGroup(a.group, a.path, a.order)
    const ob = orderInGroup(b.group, b.path, b.order)
    if (oa !== ob) return oa - ob
    return a.order - b.order
  })

  const seenPath = new Set<string>()
  const seenTitle = new Set<string>()
  const result: MenuItem[] = []
  for (const item of merged) {
    if (seenPath.has(item.path)) continue
    const key = normalizeTitle(item.title)
    if (seenTitle.has(key)) {
      if (!warned) {
        warned = true
        console.warn(`[menu] 检测到重复菜单标题「${item.title}」（${item.path}），已保留先出现的项`)
      }
      continue
    }
    seenPath.add(item.path)
    seenTitle.add(key)
    result.push(item)
  }
  return result
}

/** 分组后的菜单（仅返回非空分组，顺序与 MENU_GROUPS 一致） */
export function groupedMenus(has: (code: string) => boolean): MenuGroupItems[] {
  const items = visibleMenus(has)
  return MENU_GROUPS.map((group) => ({
    ...group,
    items: items.filter((item) => item.group === group.key)
  })).filter((group) => group.items.length > 0)
}
