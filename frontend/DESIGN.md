# Cenkor DataHub 前端设计规范（DESIGN.md）

> 版本：v1.2（2026-12-25）· 适用：`frontend/src` 宿主页面与 `components/ui` 原语库
> 风格代号：**Calm Precision · 精密控制台**（冷静、精确、可追溯的工业数据控制台）
> 唯一实现来源：`frontend/src/styles/tokens.css`；本文件是设计约束与 Agent 复用说明，不替代令牌文件。

---

## 1. Theme（主题与气质）

- **定位**：面向制造业私有化部署的「精密控制台」。高信息密度但层级清晰，用克制的深墨侧栏 + 浅灰画布 + 青玉品牌色建立工程可信感，与 Cenkor Admin 的青绿视觉对齐。
- **五个标志元素**
  1. **深墨侧栏（Ink）**：`#0e1626` 底、`rgba(255,255,255,.08)` 分隔线、激活项左侧 3px 高亮描边。
  2. **青玉品牌（Cenkor Jade）**：对齐 `cenkor-admin` 的 `oklch(0.62 0.165 165)` 色系，按钮/链接/焦点使用 `#007f69`（hover `#006755`），浅底 `#ebfbf7`，大色块点缀 `#00a186`；成功色下移至草绿 `#226529` 以与品牌区分。
  3. **等宽标识**：Key、版本、cron、trace、checkpoint 等技术文本用自托管 JetBrains Mono（latin 子集）。
  4. **克制的状态色**：绿/琥珀/红仅用于状态点、徽标、告警条；文字角色对白底 ≥4.5:1。
  5. **干净的表格语法**：表头浅灰底 + overline 小字、行 hover 冷灰、数字列 `tabular-nums` 右对齐。
- **主题模式**
  - 浅色：默认（`:root, [data-theme='light']`）。
  - 暗色：`html[data-theme='dark']`，**仅宿主页面**生效；顶栏/侧栏/画布/卡片/表格/弹层全部跟随。
  - **插件页声明**：闭源插件页硬编码浅色，本期不跟随暗色；宿主在插件路由容器上强制 `data-theme="light"`（`App.vue`），保证插件页在暗色壳层下仍为可读浅色。暗色偏好在扩展页触发三处声明：左下角 `.dh-theme-note` 说明条（`role=note`，可关闭、不持久化）、顶栏主题按钮 `title`、用户下拉 `.dh-dropdown__hint`。
  - 主题偏好持久化于 `localStorage['datahub.ui.theme']`；首次访问跟随 `prefers-color-scheme`。

## 2. Palette（色彩令牌）

所有颜色只允许通过 `--dh-*` 引用；`#hex`、`rgba()` 仅可出现在 `tokens.css`。

### 2.1 品牌与中性阶（浅色，Cenkor Jade）

| 角色 | Token | 值 |
|---|---|---|
| 品牌主色 | `--dh-color-brand` | `#007f69` |
| 品牌 hover / active | `--dh-color-brand-hover` / `-active` | `#006755` / `#004a3d` |
| 品牌浅底 | `--dh-color-brand-soft` | `#ebfbf7` |
| 画布 | `--dh-color-canvas` | `#f6f7f9` |
| 卡片表面 | `--dh-color-surface` | `#ffffff` |
| 弱表面 / hover | `--dh-color-surface-subtle` / `-hover` | `#fbfcfd` / `#f1faf7` |
| 边框 / 强边框 | `--dh-color-border` / `-strong` | `#e3e6eb` / `#cbd1da` |
| 控件边框 | `--dh-color-border-control` | `#7c8ba1`（≥3:1） |
| 正文 / 次要 / 辅助 | `--dh-color-text` / `-secondary` / `-muted` | `#141c26` / `#475466` / `#626e80` |
| 占位 / 禁用文字 | `--dh-color-text-placeholder` / `-disabled` | `#98a2b0` / `#98a2b0` |
| 侧栏底 / 高亮 | `--dh-ink-900` / `--dh-ink-accent` | `#0e1626` / `#34b59e` |
| 侧栏文字 / 弱化 | `--dh-ink-text` / `--dh-ink-muted` | `#a8b3c4` / `#7c8aa0` |

### 2.2 语义色（默认文字角色 / `-solid` 图形 / `-bg` 浅底）

| 语义 | 文字 | solid | bg | border |
|---|---|---|---|---|
| 成功 success | `#226529` | `#2e8b3c` | `#e9f7ea` | `#b8e2bc` |
| 警告 warning | `#9a5b06` | `#d97706` | `#fdf3e1` | `#f5d9a8` |
| 危险 danger | `#b42318` | `#e5484d` | `#fdecec` | `#f8c9c9` |
| 信息 info | `#1c5c8c` | `#3186e9` | `#eaf4fd` | `#bedcf8` |
| 中性 neutral | `#475466` | `#98a2b0` | `#eef0f3` | `#cbd1da` |
| 危险按钮 | `#b42318`（hover `#97190f`） | — | — | — |

强调色 Signal Amber `#d97706` 仅用于数据高亮（如趋势/实时指示），不做大面积背景。

### 2.3 暗色主题（宿主页）

| 角色 | 暗色值 |
|---|---|
| 画布 / 卡片 / 弱表面 | `#0b1315` / `#111d20` / `#0e1719` |
| 边框 / 控件边框 | `#22363a` / `#5d7290` |
| 正文 / 次要 / 辅助 | `#e6ecf5` / `#b4c0d3` / `#8e9db5` |
| 品牌 / hover | `#007f69` / `#008771` |
| 链接 / 焦点 | `#72d6c1` / `#72d6c1` |
| 成功 / 警告 / 危险 / 信息（文字） | `#6dd47e` / `#f0b15a` / `#f79b94` / `#8dc3f8` |
| 危险按钮 / hover | `#c53030` / `#d64545` |
| 表格表头 / hover / 选中 | `#0e1719` / `#17262a` / `#0e342d` |
| 遮罩 / 顶栏底 | `rgba(2,6,15,.66)` / `rgba(11,18,32,.82)` |

### 2.4 数据可视化色序（8 色）

`#00a186 · #3186e9 · #d97706 · #855bdc · #d24c49 · #308a39 · #008199 · #bc61a0`
（`--dh-viz-1 … --dh-viz-8`；不引入图表库，微趋势用内联 SVG `DhSparkline`。）

### 2.5 兼容别名（不可删除）

`--bg --panel --border --text --text-muted --primary --primary-dark --ok --warn --danger --sidebar-bg --radius`
映射到对应 `--dh-*`，供旧全局类与 7 个闭源插件继续使用；插件页零改动继承新皮肤。

## 3. Typography（字体与文字）

| 角色 | Token | 规格 |
|---|---|---|
| Display | `--dh-text-display` | 700 · 28/36 · `-0.02em` |
| H1 页面标题 | `--dh-text-h1` | 600 · 22/30 · `-0.01em` |
| H2 卡片标题 | `--dh-text-h2` | 600 · 16/24 |
| H3 分组标题 | `--dh-text-h3` | 600 · 14/20 |
| 正文 / 强调正文 | `--dh-text-body` / `-strong` | 400 / 500 · 14/22 |
| 小字 / 强调小字 | `--dh-text-sm` / `-strong` | 400 / 500 · 13/20 |
| 说明 caption | `--dh-text-caption` | 400 · 12/18 |
| 分组 overline | `--dh-text-overline` | 600 · 11/16 · `0.08em` |
| KPI 数值 | `--dh-text-kpi` | 600 · 28/34 · `tabular-nums` |
| 等宽文本 | `--dh-text-mono` | 400 · 12.5/18 · JetBrains Mono 栈 |

- 字重仅 400 / 500 / 600 / 700（KPI/Display 允许 700），不引入更多档位。
- 字体栈：`'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', 'PingFang SC', 'HarmonyOS Sans SC', 'Microsoft YaHei UI', 'Microsoft YaHei', 'Noto Sans CJK SC', sans-serif`；等宽：`'JetBrains Mono', ui-monospace, SFMono-Regular, Menlo, Consolas, monospace`。
- **字体自托管（Phase 7）**：`src/styles/fonts.css` 在样式入口首位引入，声明两组 `@font-face`（`format('woff2-variations')`、`font-display: swap`、官方 latin `unicode-range`）：
  - `Inter`：wght `100 900` 可变，`inter-latin-wght-normal.woff2` 48.4 KB（`@fontsource-variable/inter@5.3.2`）
  - `JetBrains Mono`：wght `100 800` 可变，`jetbrains-mono-latin-wght-normal.woff2` 40.4 KB（`@fontsource-variable/jetbrains-mono@5.3.1`）
  - 源文件位于 `src/assets/fonts/`，经 Vite 哈希后从本域 `/assets/*.woff2` 提供；**不引用任何外部 CDN**，满足离线/内网部署与 `font-src 'self'`。
  - 中文与拉丁扩展字符由字体栈后续系统字体回退（PingFang SC / HarmonyOS Sans SC / Microsoft YaHei / Noto Sans CJK SC）；字重只使用 400/500/600/700，禁止再引入新字族或新字重文件。
  - 许可：SIL Open Font License 1.1，全文随产物发布在 `/fonts/OFL-Inter.txt`、`/fonts/OFL-JetBrainsMono.txt`。
- 数字：表格数字列右对齐 + `font-variant-numeric: tabular-nums`；时间/ID/Key/cron 用等宽。

## 4. Components（组件原语与状态）

原语位于 `src/components/ui/`，按需 `import`，不全局注册；样式类集中在 `styles/components.css`，旧页面/插件使用 `styles/legacy.css`。

| 组件 | 关键类 / 契约 | 状态与可访问性 |
|---|---|---|
| `DhButton` | `.btn.dh-btn` + `primary/secondary/ghost/subtle/danger/danger-solid`、`sm/md/lg`、`block`、`icon/iconRight/loading` | `disabled`/`loading` 同置 `aria-busy` + spinner；`type` 可覆盖 |
| `DhIconButton` | `.dh-icon-btn`（`ghost/secondary`、`sm`） | 必填 `label` → `aria-label` + `title`；图标不裸露 |
| `DhIcon` | `.dh-icon`，24 网格内联 SVG，`currentColor`，1.75 描边 | `aria-hidden` 默认；44 个 `IconName`；扩展图标映射 `EXT_ICONS` |
| `DhField` | `.dh-field` + `label`、`hint`、`error`、`required`，作用域插槽 `{ id, describedBy, invalid }` | `label[for]`、`aria-describedby`、错误 `role=alert` |
| `DhInput` / `DhTextarea` / `DhSelect` | `.dh-input`（`--sm`、`--icon`、`--with-action`、`is-invalid`）、`.dh-select-wrap`、`.dh-textarea` | `inheritAttrs:false` 透传 `id/aria-*`；禁用/只读/清空按钮 `aria-label="清空"` |
| `DhSwitch` | `.dh-switch` + `.dh-switch__thumb` | `role="switch"` + `aria-checked`；移动端伪元素扩大 44px 触点 |
| `DhCard` | `.card.dh-card`、`.dh-card__head/__titles/__desc/__foot` | `title/description` props 或 `header/actions/footer` 插槽 |
| `DhTabs` | `.dh-tabs` / `.dh-tab` + `.dh-tab__count` | `tablist`/`tab` + `aria-selected/controls/tabindex`；←/→/Home/End 自动激活并移动焦点 |
| `DhStatusBadge` | `.dh-status.dh-status--{ok,warn,danger,info,neutral,cdc}` + `--dot` | 文本始终存在，不单靠颜色传达状态 |
| `DhEmpty` | `.dh-empty`（内联 SVG + 标题 + 说明 + 动作槽） | 默认标题「暂无数据」、主操作按需提供 |
| `DhSkeleton` | `.dh-skel--{text,card,table}`、`.dh-skeleton` | `delay` 默认 300ms，`aria-hidden`；首屏加载 >300ms 才出现 |
| `DhTable` | `.dh-table-scroll.table-scroll`（`sticky`/`maxHeight`/`label`） | 提供 `label` 时成为 `role=region tabindex=0` 滚动区；宽表在窄屏滚动 + 首列 sticky |
| `DhPagination` | `.dh-pagination` + `.dh-pagination__info` | `共 N 条 · 第 x / y 页`；上一页/下一页禁用态 |
| `DhModal` / `DhConfirm` | `.dh-overlay-root` `.dh-modal-backdrop` `.dh-modal`（`--lg`）`.dh-confirm__msg` | Teleport 到 body、`role=dialog aria-modal aria-labelledby`；`useOverlay` 负责 Esc、焦点圈定与归还、body 锁滚 |
| `DhDrawer` | `.dh-drawer`（`--narrow`）头部/主体/底部插槽 | 同上；loading 中禁止关闭；≤640px 全屏宽 |
| `DhDropdown` | `.dh-dropdown-root` `.dh-dropdown`（`--left/--right`）`.dh-dropdown__item`（`--danger`、`__sep`） | `role=menu/menuitem`；↑/↓/Home/End/Esc/Tab；选择后先归还焦点到触发按钮再派发 `select` |
| `DhTooltip` | `.dh-tooltip-host` + `.dh-tooltip-bubble[role=tooltip]` | `aria-describedby`；CSS 300ms 延迟显示 |
| `DhKpiCard` | `.stat-card.dh-kpi` + `trend`（up/down/flat）、`progress` | 进度条 `role=progressbar` + `aria-valuenow` |
| `DhSparkline` | `.dh-sparkline`（line/bar，viewBox 320×64） | `role=img aria-label`；柱 `<title>` |
| `DhCopyButton` | `.dh-icon-btn.dh-copy-btn`（`.is-copied`） | 复制后 1.2s 对勾反馈；`aria-label` |
| `DhCode` | `.dh-code` / `--block` / `--wrap` | 内联或代码块，等宽字体 |

**交互状态矩阵**：每个可交互控件必须具备 default / hover / active / focus-visible / disabled / loading（适用时）/ error（表单）七态；焦点统一 `box-shadow: var(--dh-focus-ring)`，禁止 `outline: none` 后不补焦点样式。

**Toast（`stores/notify.ts` + `App.vue`）**：最多 3 条；成功/信息 4s、错误 8s；hover 暂停计时条；`traceId` 可展开并复制；`TransitionGroup` 进出场 180ms。

## 5. Layout（布局与间距）

- **壳层**：`.dh-app` 横向 Flex；`.dh-sidebar` 固定深墨导航（232px，折叠 68px，localStorage 持久化）；`.dh-main` = 顶栏 56px + `.dh-content`（`max-width: 1480px`，padding `24px 32px 48px`，居中，画布底）。
- **导航分组**：工作台（首页概览/数据源/指标工作台）、数据资产（数据集/资产目录/血缘图/指标包/看板工作室）、治理（质量规则/预警规则/事件订阅）、智能应用（AI 问数/AI 模型与用量/数据服务/异步导出）、企业（企业增强）、系统（扩展管理/用户与角色）；未知插件兜底「扩展应用」。分组来自 `src/menu.ts`，核心仅登记 4 个开源页面，其余 14 项由插件 `registerMenu` 注入。
- **顶栏**：面包屑（首页/数据源/详情 key、系统/用户与角色…）+ 环境 chip（非 prod）+ 主题切换 + 用户下拉（账号设置/关于/退出登录）。
- **页面节奏**：`.page` 纵向 `gap: 20px`；页头 `.page-head`（h1 + 说明）；卡片内边距 20px（紧凑 16px）；卡片头最小高 52px。
- **常用布局块**：`.stat-grid`（auto-fit ≥220px 的 KPI 网格）、`.dh-split / .dh-split--even`（5:7 / 1:1 双栏，≤1023 单列）、`.dh-panel`、`.dh-def`（96px+1fr 定义列表）、`.dh-mini-stats`、`.dh-banner`（info/warn/danger）、`.dh-realtime`（脉冲指示）。
- **间距刻度**：仅用 4pt 体系 `4/8/12/16/20/24/32/40/48/64`（`--dh-space-1…16`）。
- **圆角**：仅 `4/6/8/12/16/999`（输入 6、按钮 8、卡片 12、弹层 12、徽标 999）。
- **表单单栏**：Drawer/Modal 内表单使用 2 列网格（`.dh-form-grid`），≤767 单列；表单项统一 `DhField`。

## 6. Elevation & Motion（层级、阴影与动效）

- **阴影 4 级**：`--dh-shadow-1`（卡片静置）、`--dh-shadow-2`（下拉/悬浮）、`--dh-shadow-3`（弹窗/抽屉）、`--dh-shadow-4`（移动抽屉/强调浮层）。
- **z-index 阶梯**（唯一 `--dh-z-*`）：base 0 → sticky 10 → sidebar 20 → dropdown 30 → drawer-backdrop 40 → drawer 50 → modal-backdrop 60 → modal 70 → toast 80 → tooltip 90。禁止在组件里写裸数字。
- **时长**：fast 120ms（hover/焦点）、base 180ms（弹层/Toast/侧栏）、slow 240ms（抽屉/模态进入）；曲线 `--dh-ease-enter`（进入）/`--dh-ease-exit`（退出）。
- **动效原则**：只动 `opacity/transform`；不使用超过 240ms 的界面过渡；`prefers-reduced-motion: reduce` 下关闭脉冲、位移动画与骨架呼吸（`base.css` 统一处理）。

## 7. Do & Don't（约束清单）

**Do**
- 新样式只引用 `var(--dh-*)`；新增颜色/尺寸先加到 `tokens.css` 再使用。
- 页面结构：`page-head` → `card`/`stat-grid` → 表格用 `DhTable` 包裹；错误用 `DhEmpty` + 重试或 `.dh-banner--danger`；首屏用 `DhSkeleton`（`delay` 默认 300）。
- 写操作二次确认一律 `DhConfirm`（危险操作用 `danger`）；禁止 `window.confirm/alert`。
- 按钮权限用 `v-if="user.has('...')"` / `v-permission` **不渲染**而非禁用。
- 表格：`<th scope="col">`、数字列 `.num`、操作列 `@click.stop`；宽表（≥5 列）加 `.dh-table-wide` 以获得移动端横向滚动 + 首列吸附。
- 图标按钮必须提供 `label`/`aria-label`；图片必须有 `alt`；装饰元素 `aria-hidden="true"`。
- 修改后执行：`npm run type-check && npm run build`，确认 `dist/assets/index-*.css` gzip ≤30 KB。

**Don't**
- 不在 `tokens.css` 之外写裸 `#hex` / `rgba()` / 裸 `z-index` 数字；不改 `legacy.css` 的选择器名称（插件依赖）。
- 不引入 Tailwind/Sass/PostCSS 新依赖或外链字体/图标/图片；不写 CSS 嵌套、`:has()`、`color-mix()`（基线 Chromium ≥100）。
- 不把闭源插件页面/路由硬编码进开源仓（`coreMenus` 仅允许开源核心页）。
- 不用颜色作为唯一状态表达；不用纯图标按钮无提示；不给弹层做长过渡。
- 不在插件页强推暗色（插件硬编码浅色，宿主强制 `data-theme="light"` 兜底）。
- 不改 `window.Vue` / `register(ctx)` / 首行 `// plugin:<key>@<version>` 等插件契约。

## 8. Responsive（断点与适配）

| 断点 | 行为 |
|---|---|
| `≥1024px` | 桌面：侧栏 232px（可折叠 68px）+ 顶栏 56px；内容最大 1480px |
| `≤1023px` | 侧栏改为移动抽屉（264px / max 84vw，`translateX(-100%)` → `.is-open`），顶栏显示汉堡按钮，抽屉含遮罩、焦点圈定、Esc 关闭与焦点归还；内容 padding 收窄；`.dh-split` 单列 |
| `≤900px` | 表格多列策略：`.dh-table-wide` 最小宽 860px 在 `.dh-table-scroll` 内横向滚动，`th/td:first-child` sticky 吸附（含表头/hover/选中底色）；插件页旧 `.table` 由宿主兜底 `display:block; overflow-x:auto`（保留首列 sticky） |
| `≤767px` | 表单两列 → 单列；隐藏部分非关键表格列由滚动承担 |
| `≤640px` | 触控：按钮/输入/下拉/Tab/图标按钮/分页 最小高 44px（图标按钮 44×44）；`DhSwitch` 伪元素扩大触点；`DhDrawer` 全屏宽；登录页隐藏左品牌栏，仅表单 |
| `≤560px` | 顶栏隐藏用户名仅保留首字母头像；状态页卡片收紧 |

- 图片/表格/代码块不得撑破页面：**整页无横向滚动**，仅允许表格/代码块在自身容器内滚动。
- 200% 缩放可用；布局不依赖固定像素宽或 `vh` 高度做内容裁切（移动抽屉使用 `100dvh`）。
- 大屏看板（`/screen/:key`）沿用插件自带 1366×768 等比缩放（FE-5），不受宿主断点影响。

## 9. Agent Prompt Guide（给 AI 编码助手的复用指引）

1. **先读令牌再动手**：动手前阅读 `src/styles/tokens.css`、`src/components/ui/*` 与 `src/menu.ts`；颜色/字号/间距/圆角/阴影/层级一律用 token，不新造近似值。
2. **页面骨架模板**：
   ```vue
   <section class="page">
     <div class="page-head"><div><h1>页面标题</h1><p>一句说明</p></div></div>
     <div class="stat-grid"><DhKpiCard label="…" :value="…" /></div>
     <div class="card">
       <div class="card-head"><h2>列表</h2><div class="card-actions"><DhButton icon="refresh" :loading="loading" @click="load">刷新</DhButton></div></div>
       <DhSkeleton v-if="loading && !loaded" variant="table" :rows="6" :delay="0" />
       <DhTable v-else-if="rows.length" label="列表"><table class="table dh-table-wide">…</table></DhTable>
       <DhEmpty v-else title="暂无数据" description="…" />
     </div>
   </section>
   ```
3. **CRUD 交互模板**：写操作 → `DhConfirm`（`danger`/`loading`）；新增/编辑 → `DhDrawer` + `DhField` 字段级错误 + 顶部 `.dh-banner--danger` 汇总；行操作 → `DhDropdown`（`DhIconButton label="任务操作"` 触发）；结果 → `notify('success'|'error', msg, traceId)`。
4. **状态语义**：成功 `ok` / 进行中 `info` / 注意 `warn` / 失败 `danger` / 停用 `neutral` / 实时流 `cdc`；`DhStatusBadge` 的 `dot` 用于表格，普通用法用于卡片。
5. **路由与菜单**：页面加在 `src/pages/` + `router/index.ts`（`meta: { title, permission }`）；开源核心菜单在 `menu.ts` 的 `coreMenus`，闭源扩展菜单禁止写入开源仓，由插件 `registerMenu` 注入。
6. **插件页边界**：插件路由 `meta.extKey` 由 `App.vue` 自动包裹 `.dh-root[data-theme="light"]`；不要修改插件 `plugin.js`，宿主样式通过 `legacy.css` 选择器兼容。
7. **主题**：新增宿主样式若含颜色，必须同时在 `tokens.css` 的 `:root,[data-theme='light']` 与 `html[data-theme='dark']` 定义对应变量，并在暗色下检查对比度（正文/辅助 ≥4.5:1、控件边界 ≥3:1）。
8. **自检清单**：`vue-tsc` 0 error；`npm run build` 成功且 CSS gzip ≤30 KB；无裸 hex/z-index；无 `window.confirm`；键盘可操作（Tab 顺序合理、Esc 关闭浮层并归还焦点）；390px 无整页横向滚动；控制台 0 error。
9. **新增原语步骤**：`components/ui/DhXxx.vue`（`<script setup lang="ts">` + 明确 props/emits + 可访问性）→ `styles/components.css` 追加 `Phase X` 注释块 → 在开发环境 `/dev/ui`（`pages/dev/UiKitPage.vue`，仅 DEV 路由）补充示例 → 页面按需引入。
10. **禁止事项速查**：不写 `window.confirm/alert`；不写内联 `style="color:#..."`；不重命名 `legacy.css` 的旧类；不引第三方图标/字体/CDN；不提交 `dist/` 之外的临时截图脚本到开源仓（截图脚本存于本地工作区）。
