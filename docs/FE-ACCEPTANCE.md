# FE-1 ~ FE-7 前端验收记录

> 对应设计：[09-前端页面清单与看板设计器.md](../../datahub-design/09-前端页面清单与看板设计器.md) 第 9 节
> 环境：宝塔形态（WSL），`VERSION=0.1.0`，扩展 4 个（metric-engine / manufacturing-metrics / governance / dashboard-studio@1.0.1），head=`20261222_1600_dashboard_studio`
> 自动化脚本：[scripts/verify_fe.py](../scripts/verify_fe.py)（FE-1~FE-4）

| 编号 | 验收点 | 方式 | 结果 |
|---|---|---|---|
| FE-1 | 无 `dashboard:write` 用户打开设计器 | 接口 + 浏览器 | **PASS** |
| FE-2 | 属性面板只列指标可用维度 | 接口 | **PASS** |
| FE-3 | 保存后布局无损、筛选联动 | 接口 | **PASS** |
| FE-4 | 组件钉版：旧版口径不被追溯修改 | 接口 | **PASS** |
| FE-5 | 1366×768 大屏等比缩放、无滚动 | 浏览器（viewport 1366×768） | **PASS** |
| FE-6 | 禁用扩展后菜单消失、启用后恢复 | 接口 + 浏览器 | **PASS** |
| FE-7 | 资源被 SPA 兜底时 `check:assets` 报错 | 本地 HTTP 假服务 + `check:assets` | **PASS** |

## FE-1 只读用户不可进入设计器

接口（`verify_fe.py`）：

```
PASS FE-1 只读用户权限含 dashboard:read、不含 write/publish | perms=['datahub:dashboard:read']
PASS FE-1 只读用户可查看看板（read 允许） | http=200
PASS FE-1 只读用户修改/发布/新建看板均 403 | put=403 publish=403 create=403
```

浏览器（`authz_viewer` 登录，直接访问 `/ext/dashboard-studio/studio/prod_demo/edit`）：

```
viewer_sees_dashboard_menu=true
url=http://localhost/403?from=/ext/dashboard-studio/studio/prod_demo/edit
text=403 · 无访问权限 当前账号缺少该页面所需的权限码（/ext/dashboard-studio/studio/p…
has_designer_toolbar=false
```

结论：只读用户能看到「看板工作室」菜单（read 允许），但设计器路由被守卫拦到 403 页，画布与工具栏均不渲染。

## FE-2 属性面板只列指标可用维度

```
PASS FE-2 指标详情返回可用维度列表 | dimensions=['date','line','machine']
PASS FE-2 抽检指标维度来自指标定义（非前端硬编码） | sample={'output_qty': ['date','workshop','line'], 'availability': ['date','line','machine']}
```

结论：属性面板的维度建议来自 `GET /metrics/{key}` 的 `dimensions`，不是前端写死列表。

## FE-3 布局无损与筛选联动

```
PASS FE-3 保存后读回布局与设计完全一致（无损） | components=['c1','c2','c3','c4','c5']
PASS FE-3 全部组件渲染成功 | ok=5/5
PASS FE-3 日期筛选联动生效（7 天 vs 30 天渲染结果不同）
```

## FE-4 组件钉版

```
PASS FE-4 指标 completion_rate 存在多个历史版本 | versions=[1,2,3,4,5]
PASS FE-4 同一看板两组件分别按 v1 / v5 渲染 | old=1 new=5
PASS FE-4 看板渲染结果与指定版本指标查询一致 | old_rows=7 new_rows=7
```

结论：同一看板可同时钉不同口径版本，渲染结果与「按版本查询指标」逐行一致（口径不被追溯修改）。

## FE-5 大屏 1366×768 等比缩放

```
url=http://localhost/screen/equip_demo
info={"iw":1366,"ih":768,"sw":1366,"sh":768,"tr":"matrix(0.711111, 0, 0, 0.711111, -960, -540)"}
```

`min(1366/1920, 768/1080) = 0.7111`，`scrollWidth/scrollHeight` 均等于视口 → 大屏无滚动条、等比缩放正确；内容（OEE 数值/仪表/趋势/可用率/性能率/停机明细）完整渲染。

## FE-6 禁用扩展后菜单消失

```
BEFORE:   看板工作室=true 预警规则=true
enabled_after_disable=metric-engine,manufacturing-metrics,governance
DISABLED: 看板工作室=false 预警规则=false
enabled_after_enable=metric-engine,manufacturing-metrics,governance,dashboard-studio
RESTORED: 看板工作室=true 预警规则=true
```

结论：菜单由 `/api/v1/extensions/enabled` 驱动，禁用扩展后立即消失，启用后恢复，无需重启前端。

## FE-7 资源被 SPA 兜底时校验失败

用本地 HTTP 服务对 `/.app-assets/<key>/plugin.js` 返回 `index.html`（模拟 Nginx 缺 `^~` 被 SPA 兜底），执行 `node scripts/check-assets.mjs --url http://127.0.0.1:18911`：

```
[check:assets] FAIL dashboard-studio: …/plugin.js 返回 HTML（Nginx 缺少 ^~ /.app-assets/ 配置）
RESULT: PASS（html 兜底被识别）
```

反向对照：真实站点 `npm run check:assets -- --url http://localhost` → `PASS keys=core,dashboard-studio,governance,manufacturing-metrics,metric-engine`。

## 本轮为 FE 验收修复的问题

1. **只读用户加载不到插件**：插件加载原先依赖管理员接口 `GET /extensions?status=enabled`，普通用户 403 导致菜单/路由整体缺失。新增 `GET /api/v1/extensions/enabled`（任意登录用户可读，仅返回 key/name/version/status），前端改为调用该接口。
2. **刷新插件路由 404**：`/screen/:key`、`/ext/...` 在刷新或直接打开时先匹配到 `not-found`，而插件路由在布局挂载后才注册。改为在路由守卫中先加载插件再重新解析当前地址。
3. **插件重复加载**：`loadPlugins` 增加单例 Promise 缓存，避免守卫与布局同时触发重复注册。

## 回归结果

- `scripts/verify_fe.py`：**11/11 PASS**
- `scripts/smoke_m3.py`：**ALL PASS**
- `scripts/guard.sh`：**GUARD PASS**
- `post-deploy-check.sh --form baota`：**RESULT: PASS 16/16**

---

## UI 改版验收（2026-12-25，Phase 0–7，版本保持 0.2.0）

> 设计规范：[frontend/DESIGN.md](../../frontend/DESIGN.md) · 方案：[DataHub-前端UI现状分析与新UI开发方案](../DataHub-前端UI现状分析与新UI开发方案-20261225.md)
> 线上：`https://datahub.023ent.net`（宝塔形态 vm43），回滚包：`/tmp/p7_fe_dist_backup.tgz`（另有 p0–p6 各阶段备份）

### 已确认决策

| 决策项 | 结论 |
|---|---|
| 菜单分组 | 采用推荐分组：工作台（首页概览/数据源/指标工作台）· 数据资产（数据集/资产目录/血缘图/指标包/看板工作室）· 治理（质量规则/预警规则/事件订阅）· 智能应用（AI 问数/AI 模型与用量/数据服务/异步导出）· 企业（企业增强）· 系统（扩展管理/用户与角色）；`关于` 收进用户下拉与侧栏底部版本号 |
| 字体 | 自托管 Inter / JetBrains Mono woff2 子集（`font-display: swap`，无外链） |
| 浏览器基线 | Chromium / Edge ≥ 100（仅使用 CSS 变量、Grid/Flex、`:focus-visible`，不使用 `:has()`/`color-mix()`） |
| 暗色主题 | 本期纳入，**仅宿主页**；插件页保持浅色（`App.vue` 对 `meta.extKey` 路由强制 `data-theme="light"`），并在文档中声明「扩展页暂不支持暗色」 |

### 验收结果

| 编号 | 验收点 | 方式 | 结果 |
|---|---|---|---|
| UI-0 | 闭源插件语法修复与重新打包（`data-service@1.1.1`、`enterprise@1.1.1` 等 7 插件 + core）、`pack.py` 语法校验、`ext_registry` 7 个 enabled、控制台 0 error | `check_plugin_syntax` + 线上 `check:assets` + CDP | **PASS** |
| UI-1 | 令牌唯一源：`tokens.css` 含 `--dh-*` 与 12 个旧变量别名；`legacy.css` 21 个旧类重绘；页面 scoped 无裸 hex / 裸 z-index | 静态 grep + 构建 | **PASS** |
| UI-2 | 对比度：浅色 19 对 + 暗色矩阵全部 ≥4.5:1（正文/辅助/链接/按钮），控件边框 ≥3:1 | `contrast_check.mjs` | **PASS** |
| UI-3 | 新壳层：6 组 18 项菜单（4 开源 + 14 插件注入）、面包屑、用户下拉（账号设置/关于/退出登录）、折叠持久化、暗色切换、登录双栏、403/404 | CDP 1440×900 | **PASS** |
| UI-4 | 移动抽屉（390）：开合、`aria-expanded`、遮罩、焦点入抽屉、Esc 关闭并归还汉堡焦点、body 锁滚恢复 | CDP 390×844 | **PASS** |
| UI-5 | 暗色下插件页保持浅色：`.dh-root[data-theme=light]` 下卡片底色 `rgb(255,255,255)`、文字 `rgb(15,23,42)` | CDP `/ext/data-service` | **PASS** |
| UI-6 | FE-6：禁用 `ai-query` 菜单项消失，重新启用后恢复 18 项 | API + 浏览器 | **PASS** |
| UI-7 | 原语库：21 个 `Dh*` 组件 + `useOverlay` + 图标集 44 个；`/dev/ui` 仅 DEV 路由（生产 chunk 不存在） | `vite build` 产物 + `/dev/ui` 交互 | **PASS** |
| UI-8 | 数据源详情：4 Tab（`?tab=` 刷新保留）、只读 `canWrite` 隐藏全部写按钮、Drawer 11 字段（Key 规则 / JSON 校验 / 自动目标表）、`DhConfirm` 删除与重置断点、CDC 3s 轮询/暂停/展开/看板刷新列 | CDP 交互脚本 | **PASS** |
| UI-9 | 列表/首页/扩展/用户/账号/关于：搜索清空、分页、连接器 15 个、KPI 4 卡 + 自检 16 项 + 自绘趋势、扩展卸载确认、改密四条校验、版本一致性 CHK-15 | CDP 交互脚本 | **PASS** |
| UI-10 | 无 `window.confirm/alert`；列表首屏骨架（`delay` 300ms）；Toasts 最多 3 条、hover 暂停、trace 可展开复制 | 静态 grep + 浏览器 | **PASS** |
| UI-11 | 只读视角（拦截 `/auth/me` 去除 `source:write`/`extension:admin`）：数据源详情无新建任务/行下拉/CDC 启停与重置；扩展路由跳 403 | CDP Fetch 拦截 | **PASS** |
| UI-12 | 六视口（1440/1280/1024/768/390/360）× 8 页（含插件页）无整页横向滚动、控制台 0 error；390 下宽表容器内滚动 + 首列 sticky；插件旧 `.table` 宿主兜底横向滚动（data-service 390 `doc=390`） | CDP 六视口巡检 | **PASS** |
| UI-13 | 移动触控：`.btn`/`.dh-icon-btn`/`.dh-input`/`.dh-tab`/分页 ≥44px，`DhSwitch` 伪元素命中区 44px；Drawer 390 全屏 390×844 | CDP 390 | **PASS** |
| UI-14 | 键盘全流程：登录 Tab 顺序与空格提交 → 跳过导航聚焦 `main` → 导航/列表回车进入 → Tabs ←/→ 切换并同步 `?tab=` → 下拉 ↑/↓/Esc 焦点归还 → 确认框 Esc 关闭焦点回触发按钮 → Drawer 键盘打开/Shift+Tab 圈定/Esc 归还 | CDP 键盘事件 | **PASS** |
| UI-15 | 可访问性静态审计（9 页）：交互元素无缺失可访问名、`th scope` 齐全、无重复 id、单 h1、`lang=zh-CN`、标题唯一、Tab 与 `tabpanel` 关联完整、无 `<img>` 缺 alt | CDP 脚本 | **PASS** |
| UI-16 | 体积：主 CSS `index-QWTmina9.css` raw 63,102 B / **gzip 11,023 B（≤30 KB）**；主 JS `index-ClA1g0cj.js` gzip 92,907 B（较 Phase 3 +约 0.3 KB） | `vite build` + `gzip -c` | **PASS** |
| UI-17 | 工程门禁：`npm run type-check` 0 error、`npm run build` 通过、`scripts/guard.sh` PASS、`delivery_check.sh` **69/69 PASS**、`post-deploy-check.sh --form baota` **16/16 PASS**、`/health/deep` `all_ok=true` version 0.2.0 | 线上执行 | **PASS** |
| UI-18 | CDC 回归：`smoke_cdc.py` **32 项 PASS**、`smoke_cdc_e2e.py` **16 项 PASS** | 线上执行 | **PASS** |
| UI-19 | 字体自托管：`document.fonts` 两组 face 均 `loaded`（Inter 100–900 / JetBrains Mono 100–800）；`document.fonts.check` 三项 `true`；`body` 计算字体首项 `Inter`、`.dh-code` 首项 `JetBrains Mono` | CDP `/`（生产） | **PASS** |
| UI-20 | 无外链与字体传输：跨域请求 **0**；两个 woff2 均由本域返回 `200 font/woff2`（48,368 B / 40,404 B，合计 88.8 KB ≤110 KB）；控制台 0 error/0 warning；`font-display: swap` 无遮挡文字 | CDP Network/Log | **PASS** |
| UI-21 | 暗色范围声明：暗色偏好下宿主页无说明条且 `html[data-theme=dark]`；插件页 `/ext/data-service` 根节点 `data-theme=light`（背景 `rgb(244,246,250)`）、左下角 `role=note` 说明条（可关闭，重进重现），主题按钮 `title` 与用户下拉提示文案同步；390 视口说明条不溢出（`doc=390`），宿主页不出现 | CDP 1440/390 | **PASS** |
| UI-22 | Phase 7 体积与门禁：主 CSS `index-Da52TFby.css` raw 65,137 B / **gzip 11,243 B（≤30 KB）**；主 JS gzip 93.56 KB；`type-check` 0 error；`guard.sh` PASS、`delivery_check.sh` 69/69 PASS、`post-deploy-check.sh --form baota` 16/16 PASS、`/health/deep` `all_ok=true` 16/16 | 构建 + 线上执行 | **PASS** |

### 发布与回滚

- 前端产物打包包含 `VERSION / index.html / build-info.json / assets / fonts`（`fonts/` 为 OFL 许可文本），不覆盖 `.app-assets/.htaccess/.user.ini/.well-known`。
- 每次发布前备份 `dist` 为 `/tmp/pN_fe_dist_backup.tgz`（Phase 7 起备份含 `fonts`），替换后 `chown -R www:www`；回滚 = 解压备份 + 还原 `assets`/`fonts`，无需重启 API。
- 源码提交：`likele001/cenkor-datahub` 主线 `main`（Phase 1 `65860d1` → Phase 2 `9735cd3` → Phase 3 `6c153cb` → Phase 4 `f889b5c`/`908949e` → Phase 5 `79a4274`/`6ebac5e` → Phase 6 `8f6448f` → Phase 7 见 `git log`）。
- 补充说明：暗色主题仅覆盖宿主页面；闭源扩展页因硬编码浅色由宿主强制浅色渲染，并在扩展页左下角给出一次性说明（`.dh-theme-note`），扩展侧改用 `var(--primary)`/`--dh-*` 后可在后续版本统一暗色。
