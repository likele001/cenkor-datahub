/**
 * 内联 SVG 图标集（24×24 网格、1.75 描边、currentColor、圆角端点）。
 * 全部手写路径，不引入图标库/字体；由 DhIcon.vue 渲染。
 * 新增图标时同步补充 ICON_PATHS 与（如需）映射表。
 */
export const ICON_PATHS = {
  home: '<path d="M3 10.5 12 3l9 7.5"/><path d="M5 9.5V21h14V9.5"/><path d="M9.5 21v-6h5v6"/>',
  database:
    '<ellipse cx="12" cy="5.5" rx="8" ry="3"/><path d="M4 5.5v6c0 1.66 3.58 3 8 3s8-1.34 8-3v-6"/><path d="M4 11.5v6c0 1.66 3.58 3 8 3s8-1.34 8-3v-6"/>',
  plug: '<path d="M9 3v5"/><path d="M15 3v5"/><path d="M6 8h12v3a6 6 0 0 1-12 0V8Z"/><path d="M12 17v4"/>',
  shield:
    '<path d="M12 3 4.5 6v6c0 4.4 3.2 7.7 7.5 9 4.3-1.3 7.5-4.6 7.5-9V6L12 3Z"/><path d="m9 12 2 2 4-4"/>',
  users:
    '<circle cx="9" cy="8" r="3.2"/><path d="M3 20c0-3.3 2.7-5.5 6-5.5s6 2.2 6 5.5"/><path d="M16 5.2a3.2 3.2 0 0 1 0 5.6"/><path d="M18 14.7c2 .8 3 2.6 3 5.3"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v5"/><path d="M12 7.5h.01"/>',
  settings:
    '<circle cx="12" cy="12" r="3"/><path d="M12 2.8v2.4M12 18.8v2.4M2.8 12h2.4M18.8 12h2.4M5.5 5.5l1.7 1.7M16.8 16.8l1.7 1.7M18.5 5.5l-1.7 1.7M7.2 16.8l-1.7 1.7"/>',
  search: '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>',
  refresh:
    '<path d="M20 11a8 8 0 0 0-14.3-4.3L4 8.5"/><path d="M4 4v4.5h4.5"/><path d="M4 13a8 8 0 0 0 14.3 4.3L20 15.5"/><path d="M20 20v-4.5h-4.5"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  x: '<path d="m6 6 12 12M18 6 6 18"/>',
  check: '<path d="m4.5 12.5 5 5 10-11"/>',
  alert: '<path d="M12 4 2.8 19.5h18.4L12 4Z"/><path d="M12 9.5v4.5"/><path d="M12 17h.01"/>',
  'chevron-right': '<path d="m9 5 7 7-7 7"/>',
  'chevron-down': '<path d="m5 9 7 7 7-7"/>',
  'chevron-left': '<path d="m15 5-7 7 7 7"/>',
  filter: '<path d="M3.5 5h17l-6.5 8v6l-4 2v-8L3.5 5Z"/>',
  play: '<path d="M7 4.5 19 12 7 19.5v-15Z"/>',
  pause: '<path d="M8 5v14M16 5v14"/>',
  trash:
    '<path d="M4 7h16"/><path d="M9.5 7V4.5h5V7"/><path d="M6.5 7l1 13h9l1-13"/><path d="M10 11v5.5M14 11v5.5"/>',
  edit: '<path d="M4 20h4L19 9l-4-4L4 16v4Z"/><path d="m13.5 6.5 4 4"/>',
  copy: '<rect x="8.5" y="8.5" width="11" height="11" rx="2"/><path d="M15.5 8.5V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v7.5a2 2 0 0 0 2 2h2.5"/>',
  external:
    '<path d="M13 5h6v6"/><path d="M19 5 11 13"/><path d="M19 14v4a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1h4"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5.3l3.5 2"/>',
  activity: '<path d="M3 12h4l2.5-6.5 4.5 13L16.5 12H21"/>',
  zap: '<path d="M13 2.5 4.5 13.5H11l-1 8 8.5-11H12l1-8Z"/>',
  layers:
    '<path d="m12 3 9 5-9 5-9-5 9-5Z"/><path d="m3 12.5 9 5 9-5"/><path d="m3 16.5 9 5 9-5"/>',
  chart: '<path d="M4 20V4"/><path d="M4 20h16"/><path d="m7 15 4-4 3 3 5-6"/>',
  gauge:
    '<path d="M4 17a8.5 8.5 0 1 1 16 0"/><path d="m12 14 4-5"/><circle cx="12" cy="15" r="1.6"/>',
  sparkles:
    '<path d="m12 3 1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8L12 3Z"/><path d="m18.5 15 .8 2.2 2.2.8-2.2.8-.8 2.2-.8-2.2-2.2-.8 2.2-.8.8-2.2Z"/>',
  file: '<path d="M6 3h8l4 4v14H6V3Z"/><path d="M14 3v4h4"/><path d="M9 12h6M9 16h6"/>',
  upload: '<path d="M12 16V4"/><path d="m7.5 8.5 4.5-4.5 4.5 4.5"/><path d="M4 16v4h16v-4"/>',
  download: '<path d="M12 4v12"/><path d="m7.5 11.5 4.5 4.5 4.5-4.5"/><path d="M4 16v4h16v-4"/>',
  lock: '<rect x="5" y="10.5" width="14" height="10" rx="2"/><path d="M8 10.5V7.5a4 4 0 0 1 8 0v3"/><path d="M12 14.5v2.5"/>',
  logout:
    '<path d="M10 4H5v16h5"/><path d="M15 8.5 18.5 12 15 15.5"/><path d="M9 12h9.5"/>',
  menu: '<path d="M4 6.5h16M4 12h16M4 17.5h16"/>',
  'more-horizontal':
    '<circle cx="5.5" cy="12" r="1.2"/><circle cx="12" cy="12" r="1.2"/><circle cx="18.5" cy="12" r="1.2"/>',
  eye: '<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12Z"/><circle cx="12" cy="12" r="3"/>',
  'eye-off':
    '<path d="M4 4l16 16"/><path d="M9.5 5.9A9.8 9.8 0 0 1 12 5.5c6 0 9.5 6.5 9.5 6.5a17 17 0 0 1-2.6 3.4"/><path d="M6.3 7.4A16.6 16.6 0 0 0 2.5 12S6 18.5 12 18.5c1.4 0 2.7-.3 3.9-.8"/><path d="M10 10a3 3 0 0 0 4 4"/>',
  'rotate-ccw': '<path d="M4 4v5h5"/><path d="M4.6 9A8 8 0 1 1 5 15.5"/>',
  'arrow-left': '<path d="M19 12H5"/><path d="m11 6-6 6 6 6"/>',
  'wifi-off':
    '<path d="m3 3 18 18"/><path d="M8.5 14.5a5 5 0 0 1 7 0"/><path d="M5 11a10 10 0 0 1 3.5-2.3"/><path d="M15.5 8.7A10 10 0 0 1 19 11"/><path d="M2 7.5a15 15 0 0 1 4-2.6"/><path d="M18 5a15 15 0 0 1 4 2.5"/><path d="M12 19h.01"/>',
  share:
    '<circle cx="6" cy="12" r="2.5"/><circle cx="17" cy="6" r="2.5"/><circle cx="17" cy="18" r="2.5"/><path d="m8.2 10.8 6.6-3.6"/><path d="m8.2 13.2 6.6 3.6"/>',
  building:
    '<path d="M4 21V5l8-2v18"/><path d="M12 9h8v12"/><path d="M7.5 8h1M7.5 12h1M7.5 16h1M15.5 13h1M15.5 17h1"/><path d="M2.5 21h19"/>',
  user: '<circle cx="12" cy="8" r="3.6"/><path d="M4.5 20c0-4 3.4-6 7.5-6s7.5 2 7.5 6"/>',
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2.5v2.5M12 19v2.5M2.5 12H5M19 12h2.5M5.2 5.2l1.8 1.8M17 17l1.8 1.8M18.8 5.2 17 7M7 17l-1.8 1.8"/>',
  moon: '<path d="M20 14.5A8.5 8.5 0 0 1 9.5 4a8.5 8.5 0 1 0 10.5 10.5Z"/>'
} as const

export type IconName = keyof typeof ICON_PATHS

/** 扩展 extKey → 默认图标（未知 extKey 回退 plug） */
export const EXT_ICONS: Record<string, IconName> = {
  core: 'home',
  'metric-engine': 'gauge',
  governance: 'shield',
  'dashboard-studio': 'chart',
  'data-service': 'plug',
  'ai-query': 'sparkles',
  'manufacturing-metrics': 'layers',
  enterprise: 'building'
}

/** 菜单 path → 图标（优先于 extKey） */
export const PATH_ICONS: Record<string, IconName> = {
  '/': 'home',
  '/source': 'database',
  '/extension': 'layers',
  '/system/users': 'users',
  '/about': 'info',
  '/ext/metric-engine/metric': 'gauge',
  '/ext/metric-engine/dataset': 'database',
  '/ext/governance/catalog': 'file',
  '/ext/governance/lineage': 'share',
  '/ext/governance/quality': 'shield',
  '/ext/manufacturing-metrics/pack': 'layers',
  '/ext/dashboard-studio/studio': 'chart',
  '/ext/dashboard-studio/alert': 'alert',
  '/ai': 'sparkles',
  '/ai/models': 'activity',
  '/events': 'zap',
  '/ext/data-service': 'plug',
  '/exports': 'download',
  '/enterprise': 'building'
}

export function resolveIcon(path: string, extKey: string): IconName {
  return PATH_ICONS[path] ?? EXT_ICONS[extKey] ?? 'plug'
}
