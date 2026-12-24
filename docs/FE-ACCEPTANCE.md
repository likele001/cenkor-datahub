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
