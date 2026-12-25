# 06 · API 契约

> 版本：v1.0 · 2026-12-21
> 实现：`backend/app/api/v1/`（开源骨架）+ `/api/extensions/{key}/`（闭源扩展路由）
> 依赖：[02](02-数据库设计-开源基础表.md)/[03](03-数据库设计-闭源语义治理表.md) 表结构；[07](07-权限脱敏与审计设计.md) 权限码
> 一致性要求：本文出现的每个字段都必须能在 02/03 的 DDL 中找到来源；每个路由都要有权限码

---

## 1. 全局约定

| 项 | 约定 |
|---|---|
| 前缀 | 核心 `/api/v1`；扩展 `/api/extensions/{key}` |
| 方法语义 | `GET` 查询、`POST` 创建/执行/复杂查询、`PUT` 全量更新、`PATCH` 局部、`DELETE` 删除 |
| 资源标识 | 一律用业务 `key`（不用自增 id），例 `/api/v1/sources/cenkor_mes` |
| 响应包 | `{"code": 0, "message": "ok", "data": {...}, "trace_id": "..."}`；`code=0` 成功 |
| 错误 | HTTP 状态码 + `code` 业务码；`data=null`，`message` 为可直接展示的中文 |
| 分页 | `?page=1&page_size=20`（上限 200）；响应 `data.items/data.total/data.page/data.page_size` |
| 时间 | 入参 `YYYY-MM-DD` 或 ISO8601 带时区；出参统一 `Asia/Shanghai` ISO8601 |
| 幂等 | 写操作支持 `Idempotency-Key` 头（24h 内同键返回首次结果） |
| 追踪 | 每请求生成 `trace_id`（`X-Trace-Id` 可透传），写日志与 `audit_log.trace_id` |
| 限流 | 默认 60 req/min/用户；指标查询 300 req/min/用户；超限 `429` |
| 版本 | 路径版本冻结；破坏性变更走 `/api/v2` |

### 1.1 统一错误码

| HTTP | code | 含义 |
|---|---|---|
| 400 | `BAD_REQUEST` | 参数结构错误 |
| 401 | `UNAUTHORIZED` | 未登录/Token 失效 |
| 403 | `FORBIDDEN` | 无权限码 |
| 403 | `SCOPE_DIMENSION_MISSING` | 行级权限无法下推（见 05 篇第 4 节） |
| 404 | `NOT_FOUND` | 资源不存在 |
| 409 | `CONFLICT` | 唯一键冲突（如 key 重复） |
| 409 | `VERSION_CONFLICT` | 口径/看板版本冲突 |
| 422 | `VALIDATION_FAILED` | 业务校验失败（`data.errors[]` 给出字段级原因） |
| 429 | `RATE_LIMITED` | 超限 |
| 500 | `INTERNAL_ERROR` | 未预期错误（不返回堆栈） |
| 503 | `DEPENDENCY_UNAVAILABLE` | PG/CH/MinIO 不可用 |
| 503 | `EXTENSION_DISABLED` | 目标扩展未启用（含 `ext_key`） |
| 504 | `QUERY_TIMEOUT` | 查询超时 |

### 1.2 鉴权

| 方式 | 头 | 用途 |
|---|---|---|
| JWT | `Authorization: Bearer <token>` | 前端 |
| API Key | `X-API-Key: dh_<prefix>_<secret>` | 外部系统调指标/数据 API |

API Key 校验：`key_prefix` 查 `app_api_key` → `sha256(完整 key)` 比对 `key_hash` → 校验 `status/expires_at` → 按 `scopes` 限制可访问路由段。

### 1.3 权限码约定

`datahub:<domain>:<action>`，`action ∈ read/write/publish/admin`。扩展注入的权限码必须由 `manifest.permissions` 声明（[10](10-扩展宿主与双仓边界.md) 第 3 节），否则视为无效声明，启动时告警。

---

## 2. 健康与自检

### `GET /api/v1/health`

```json
{"code": 0, "message": "ok", "data": {"status": "ok", "version": "0.1.0", "uptime_seconds": 812}, "trace_id": "t-1"}
```

### `GET /api/v1/health/deep`

供 [11](11-三形态部署与自检清单.md) 的 `post-deploy-check.sh` 断言，字段与 16 项自检一一对应：

```json
{
  "code": 0,
  "message": "ok",
  "data": {
    "version": "0.1.0",
    "checks": {
      "CHK-01": {"ok": true, "detail": "api=running,scheduler=running,worker=running"},
      "CHK-02": {"ok": true, "detail": "health 200"},
      "CHK-03": {"ok": true, "detail": "core=20261221_1100_rbac_full; dashboard-studio=20261222_1600_dashboard_studio; governance=20261222_1500_governance_auth; metric-engine=20261222_1300_metric_engine"},
      "CHK-04": {"ok": true, "detail": "loaded=5, registry_enabled=5"},
      "CHK-05": {"ok": true, "detail": "clickhouse write ok, latency_ms=12"},
      "CHK-06": {"ok": true, "detail": "buckets=datahub-lake,datahub-backup"},
      "CHK-07": {"ok": true, "detail": "metric=output_qty rows=7"},
      "CHK-08": {"ok": true, "detail": "disk_used_pct=41"},
      "CHK-09": {"ok": true, "detail": "owner=www:www"},
      "CHK-10": {"ok": true, "detail": "via nginx 200"},
      "CHK-11": {"ok": true, "detail": "plugin.js 200, keys=metric-engine,governance"},
      "CHK-12": {"ok": true, "detail": "ws upgrade ok"},
      "CHK-13": {"ok": true, "detail": "scheduler_heartbeat_age_s=15"},
      "CHK-14": {"ok": true, "detail": "worker_heartbeat_age_s=8, queue=0"},
      "CHK-15": {"ok": true, "detail": "VERSION=0.1.0 api=0.1.0"},
      "CHK-16": {"ok": true, "detail": "tz=Asia/Shanghai db_tz=Asia/Shanghai"}
    },
    "all_ok": true
  },
  "trace_id": "t-2"
}
```

**约定**：任一检查失败 `ok=false` 且 HTTP 返回 **503**（脚本以状态码判定），`all_ok=false`；不允许因某项实现缺失而"跳过"（缺失即 `ok=false, detail="not_implemented"`）。

---

## 3. 认证与用户

| 方法 | 路径 | 权限 | 说明 |
|---|---|---|---|
| POST | `/api/v1/auth/login` | — | 用户名密码登录，返回 JWT |
| POST | `/api/v1/auth/logout` | 登录态 | 失效当前 Token 的 jti |
| GET | `/api/v1/auth/me` | 登录态 | 当前用户 + 权限码列表 + 行级范围 |
| POST | `/api/v1/auth/password` | 登录态 | 改自己的密码 |
| GET | `/api/v1/users` | `datahub:admin` | 用户列表（分页） |
| POST | `/api/v1/users` | `datahub:admin` | 建用户 |
| PUT | `/api/v1/users/{username}` | `datahub:admin` | 改资料/角色/状态 |
| GET | `/api/v1/roles` | `datahub:admin` | 角色与权限点 |
| PUT | `/api/v1/roles/{code}/permissions` | `datahub:admin` | 改角色权限集合 |
| GET/POST | `/api/v1/api-keys` | 登录态 | 列出/创建自己的 API Key |
| DELETE | `/api/v1/api-keys/{prefix}` | 登录态 | 吊销 |
| GET | `/api/v1/audit-logs` | `datahub:admin` | 审计日志查询（`?action=&target_type=&target_key=&actor=&from=&to=&page=`，见 [07](07-权限脱敏与审计设计.md) 第 5.3 节） |

`POST /api/v1/auth/login` 请求/响应：

```json
// 请求
{"username": "admin", "password": "********"}
// 响应
{"code": 0, "message": "ok",
 "data": {"access_token": "eyJ...", "token_type": "bearer", "expires_in": 43200,
          "user": {"username": "admin", "display_name": "管理员", "is_superuser": true}},
 "trace_id": "t-3"}
```

`GET /api/v1/auth/me` 响应（前端据此控制菜单与按钮）：

```json
{"code": 0, "message": "ok",
 "data": {"username": "zhangsan", "display_name": "张三",
          "roles": ["builder"],
          "permissions": ["datahub:source:read", "datahub:metric:read", "datahub:dataset:read"],
          "scopes": {"workshop": ["A", "B"]}},
 "trace_id": "t-4"}
```

---

## 4. 数据源与同步

| 方法 | 路径 | 权限 | 说明 |
|---|---|---|---|
| GET | `/api/v1/sources/connectors` | `datahub:source:read` | 可用连接器类型 + 支持的 mode |
| GET | `/api/v1/sources` | `datahub:source:read` | 列表（`?domain=&type=&status=`） |
| POST | `/api/v1/sources` | `datahub:source:write` | 建源 |
| GET | `/api/v1/sources/{key}` | `datahub:source:read` | 详情（不含凭据明文） |
| PUT | `/api/v1/sources/{key}` | `datahub:source:write` | 改源 |
| DELETE | `/api/v1/sources/{key}` | `datahub:source:write` | 软删（有 sync_job 时 409） |
| POST | `/api/v1/sources/{key}/test` | `datahub:source:write` | 测试连接 |
| GET/POST | `/api/v1/sources/{key}/connections` | `datahub:source:read/write` | 连接列表/新增 |
| PUT | `/api/v1/sources/{key}/connections/{name}` | `datahub:source:write` | 改连接（凭据为空则不变） |
| GET | `/api/v1/sync-jobs` | `datahub:source:read` | 任务列表 |
| POST | `/api/v1/sync-jobs` | `datahub:source:write` | 建任务 |
| PUT | `/api/v1/sync-jobs/{key}` | `datahub:source:write` | 改任务（改 target_table 需 409 确认重建） |
| POST | `/api/v1/sync-jobs/{key}/run` | `datahub:source:write` | 立即执行（已在跑则 409） |
| GET | `/api/v1/sync-jobs/{key}/runs` | `datahub:source:read` | 运行历史（分页） |
| POST | `/api/v1/sync-jobs/{key}/discover` | `datahub:source:write` | 探测源表结构，返回列与建议类型 |

`POST /api/v1/sync-jobs` 请求：

```json
{
  "key": "mes_work_order_cdc",
  "name": "MES 工单 CDC",
  "source_key": "cenkor_mes",
  "connection_name": "default",
  "mode": "cdc",
  "source_table": "work_order",
  "target_schema": "ods",
  "target_table": "ods_cenkor_mes_work_order",
  "field_mapping": {"orderNo": "order_no", "qty": "plan_qty"},
  "batch_size": 5000,
  "schedule_cron": "*/5 * * * *",
  "enabled": true
}
```

`POST /api/v1/sync-jobs/{key}/run` 响应：

```json
{"code": 0, "message": "ok", "data": {"run_id": 1024, "status": "running"}, "trace_id": "t-5"}
```

---

## 5. 指标（metric-engine 扩展）

> 路由对外 `/api/v1/metrics`（由扩展覆盖开源骨架），实现体在 `/api/extensions/metric-engine/*`，网关层重写路径。

| 方法 | 路径 | 权限 | 说明 |
|---|---|---|---|
| GET | `/api/v1/metrics` | `datahub:metric:read` | 列表（`?domain=&status=&q=`） |
| GET | `/api/v1/metrics/{key}` | `datahub:metric:read` | 详情 + 当前版本 + 可用维度 |
| POST | `/api/v1/metrics` | `datahub:metric:write` | 新建（draft v1） |
| PUT | `/api/v1/metrics/{key}` | `datahub:metric:write` | 保存草稿（覆盖未发布草稿） |
| POST | `/api/v1/metrics/{key}/preview` | `datahub:metric:write` | 试算（100 行样本，不落库） |
| POST | `/api/v1/metrics/{key}/publish` | `datahub:metric:publish` | 发布当前草稿 |
| GET | `/api/v1/metrics/{key}/versions` | `datahub:metric:read` | 版本列表 |
| GET | `/api/v1/metrics/{key}/versions/{no}` | `datahub:metric:read` | 版本详情（YAML + 编译 SQL） |
| POST | `/api/v1/metrics/{key}/query` | `datahub:metric:read` | **核心查询** |
| GET | `/api/v1/dimensions` | `datahub:metric:read` | 维度列表 |

### `POST /api/v1/metrics/{key}/query`

请求：

```json
{
  "version": null,
  "dimensions": ["date", "workshop"],
  "filters": [
    {"field": "workshop", "op": "in", "value": ["A", "B"]},
    {"field": "machine", "op": "like", "value": "CNC%"}
  ],
  "time_range": {"start": "2026-12-01", "end": "2026-12-21"},
  "granularity": "day",
  "order_by": [{"field": "date", "desc": false}],
  "limit": 500,
  "include_meta": true
}
```

`op` 取值：`eq / ne / gt / gte / lt / lte / in / not_in / like / between`。

响应：

```json
{
  "code": 0,
  "message": "ok",
  "data": {
    "metric": {"key": "first_pass_yield", "name": "一次合格率", "unit": "%"},
    "metric_version": 3,
    "columns": [
      {"field": "date", "type": "date", "title": "日期"},
      {"field": "workshop", "type": "string", "title": "车间"},
      {"field": "first_pass_yield", "type": "decimal", "title": "一次合格率", "unit": "%"}
    ],
    "rows": [
      {"date": "2026-12-20", "workshop": "A", "first_pass_yield": 96.42},
      {"date": "2026-12-20", "workshop": "B", "first_pass_yield": 93.10}
    ],
    "row_count": 2,
    "cached": false,
    "elapsed_ms": 87,
    "scope_applied": {"workshop": ["A", "B"]},
    "masks_applied": []
  },
  "trace_id": "t-6"
}
```

错误示例（行级权限无法下推）：

```json
{"code": 403, "message": "该指标缺少车间维度，无法做数据隔离",
 "data": {"error": "SCOPE_DIMENSION_MISSING", "dimension": "workshop"}, "trace_id": "t-7"}
```

---

## 6. 数据集与 SQL 网关

| 方法 | 路径 | 权限 | 说明 |
|---|---|---|---|
| GET | `/api/v1/datasets` | `datahub:dataset:read` | 列表 |
| POST | `/api/v1/datasets` | `datahub:dataset:write` | 新建 |
| GET | `/api/v1/datasets/{key}` | `datahub:dataset:read` | 详情（含钉版信息） |
| PUT | `/api/v1/datasets/{key}/pins` | `datahub:dataset:write` | 改口径钉版（需 `pinned_reason`） |
| POST | `/api/v1/datasets/{key}/query` | `datahub:dataset:read` | 多指标联合查询 |
| POST | `/api/v1/sql` | `datahub:dataset:admin` | SQL 网关（默认关闭） |

`PUT /api/v1/datasets/{key}/pins` 请求：

```json
{"pins": [{"metric": "oee", "metric_version": 3, "pinned_reason": "客户验收口径冻结"}]}
```

响应中必须给出影响范围：

```json
{"code": 0, "message": "ok",
 "data": {"updated": ["oee"], "affected_dashboards": ["prod_overview", "equipment_screen"]},
 "trace_id": "t-8"}
```

### `POST /api/v1/sql`

```json
{"sql": "SELECT workshop_code, sum(finished_qty) AS qty FROM datahub_dws.dws_production_output_daily WHERE biz_date >= '2026-12-01' GROUP BY workshop_code", "limit": 1000}
```

约束（任何一条不满足直接 422）：

| 约束 | 值 |
|---|---|
| 开关 | `SQL_GATEWAY_ENABLED=true` 才可用，否则 403 |
| 只读 | 只允许单条 `SELECT`；解析出 `INSERT/UPDATE/DELETE/ALTER/DROP/CREATE/TRUNCATE/ATTACH/OPTIMIZE` 即拒绝 |
| 库白名单 | 仅 `datahub_dws/datahub_ads` |
| 超时/扫描 | `max_execution_time=QUERY_TIMEOUT_SECONDS`，`max_rows_to_read=50000000` |
| 返回行 | 强制 `LIMIT min(limit, QUERY_MAX_ROWS)` |
| 脱敏 | 结果集按 `column_mask_rule` 处理（07 篇） |
| 审计 | 必写 `audit_log(action='sql.query')`，含 SQL 全文哈希 |

---

## 7. 资产目录、血缘、质量（governance 扩展）

| 方法 | 路径 | 权限 | 说明 |
|---|---|---|---|
| GET | `/api/v1/catalog/search` | `datahub:catalog:read` | `?q=&type=&domain=&page=` |
| GET | `/api/v1/catalog/{asset_type}/{asset_key}` | `datahub:catalog:read` | 资产详情 + 描述 + 标签 + owner |
| PUT | `/api/v1/catalog/{asset_type}/{asset_key}` | `datahub:catalog:write` | 改业务描述/标签 |
| GET | `/api/v1/lineage/{asset_type}/{asset_key}` | `datahub:catalog:read` | `?direction=up|down&depth=3&column=true` |
| POST | `/api/v1/lineage/rebuild` | `datahub:catalog:admin` | 重建血缘（解析 dbt manifest + dagster） |
| GET | `/api/v1/quality/rules` | `datahub:quality:read` | 规则列表 |
| POST | `/api/v1/quality/rules` | `datahub:quality:write` | 新建规则 |
| PUT | `/api/v1/quality/rules/{key}` | `datahub:quality:write` | 改规则/启停 |
| POST | `/api/v1/quality/rules/{key}/run` | `datahub:quality:write` | 立即执行 |
| GET | `/api/v1/quality/runs` | `datahub:quality:read` | 结果历史（`?rule=&status=&from=&to=`） |

`GET /api/v1/lineage/metric/oee?direction=up&depth=3` 响应：

```json
{"code": 0, "message": "ok",
 "data": {"root": {"asset_type": "metric", "asset_key": "oee"},
          "nodes": [{"id": 11, "asset_type": "dws", "asset_key": "datahub_dws.dws_equipment_run_daily", "column": ""}],
          "edges": [{"from": 11, "to": 12, "transform": "compile", "job_key": "metric:oee"}],
          "impacted_dashboards": ["equipment_screen"]},
 "trace_id": "t-9"}
```

---

## 8. 看板与预警（dashboard-studio 扩展）

| 方法 | 路径 | 权限 | 说明 |
|---|---|---|---|
| GET | `/api/v1/dashboards` | `datahub:dashboard:read` | 列表 |
| POST | `/api/v1/dashboards` | `datahub:dashboard:write` | 新建（`layout_json` 见 09 篇） |
| GET | `/api/v1/dashboards/{key}` | `datahub:dashboard:read` | 详情（含最新 layout） |
| PUT | `/api/v1/dashboards/{key}` | `datahub:dashboard:write` | 保存（自动生成 `dashboard_version`） |
| POST | `/api/v1/dashboards/{key}/publish` | `datahub:dashboard:publish` | 发布 |
| GET | `/api/v1/dashboards/{key}/versions` | `datahub:dashboard:read` | 版本列表 |
| POST | `/api/v1/dashboards/{key}/render` | `datahub:dashboard:read` | 批量取数（一次请求返回全部组件数据） |
| GET/POST | `/api/v1/alerts` | `datahub:dashboard:read/write` | 预警规则 |
| PUT | `/api/v1/alerts/{key}` | `datahub:dashboard:write` | 改阈值/静默/通道 |

`POST /api/v1/dashboards/{key}/render` 请求：

```json
{"filters": {"date": "last_7_days", "workshop": "A"},
 "components": ["c1", "c2"],
 "refresh_cache": false}
```

响应按组件返回，单个组件失败不影响其他组件（该组件 `error` 字段非空）：

```json
{"code": 0, "message": "ok",
 "data": {"rendered_at": "2026-12-21T10:00:00+08:00",
          "components": {
            "c1": {"ok": true, "rows": [{"date": "2026-12-20", "workshop": "A", "oee": 78.5}]},
            "c2": {"ok": false, "error": "QUERY_TIMEOUT", "message": "查询超时"}}},
 "trace_id": "t-10"}
```

---

## 9. 扩展管理

| 方法 | 路径 | 权限 | 说明 |
|---|---|---|---|
| GET | `/api/v1/extensions` | `datahub:extension:admin` | 已安装列表（含状态/版本/依赖） |
| POST | `/api/v1/extensions/install` | `datahub:extension:admin` | 上传 zip 安装（multipart） |
| POST | `/api/v1/extensions/{key}/enable` | `datahub:extension:admin` | 启用（跑迁移 → 注入权限 → 挂路由） |
| POST | `/api/v1/extensions/{key}/disable` | `datahub:extension:admin` | 停用（卸路由，保留数据） |
| DELETE | `/api/v1/extensions/{key}` | `datahub:extension:admin` | 卸载（执行 downgrade，需 `?purge=true` 才删表） |
| GET | `/api/v1/extensions/{key}/health` | `datahub:extension:admin` | 扩展自身健康与钩子执行情况 |

启用失败响应必须带可读原因：

```json
{"code": 422, "message": "扩展依赖未满足：dashboard-studio 需要 metric-engine>=1.0.0",
 "data": {"error": "DEPENDENCY_UNMET", "missing": ["metric-engine"]}, "trace_id": "t-11"}
```

**扩展业务路由**：统一 `/api/extensions/{key}/...`，由 loader 挂载（[10](10-扩展宿主与双仓边界.md) 第 5 节）。核心 API 不直接暴露扩展内部实现路由。

---

## 10. WebSocket

| 路径 | 权限 | 用途 |
|---|---|---|
| `/api/ws` | 登录态（`?token=`） | 任务进度、扩展启用进度、大屏预警推送 |

协议：客户端 `{"type":"subscribe","channel":"sync:mes_work_order_cdc"}`；服务端 `{"type":"progress","channel":"...","data":{"percent":42}}`。心跳 30s，超时 90s 断开。

**部署要求**：Nginx 必须含 `location /api/ws` 的 `Upgrade/Connection` 转发，缺失即 `CHK-12` 失败（宝塔形态高频坑）。

---

## 11. OpenAPI 与前端 SDK

- `/openapi.json` 由 FastAPI 自动生成，**扩展路由必须在挂载前完成，否则 OpenAPI 缺项**（loader 挂载顺序约束）。
- 前端 SDK：`npm run gen:api` 用 `openapi-typescript` 生成 `frontend/src/api/schema.d.ts`，不手写类型。
- 契约变更流程：先改本文档 → 改实现 → CI 跑 `scripts/check_api_contract.py`（比对 `openapi.json` 与文档中的路由表，缺项即失败）。

---

## 12. 路由与文档一致性清单（CI 校验）

| 校验 | 规则 |
|---|---|
| 路由全覆盖 | 本文表格中每条路由都出现在 `openapi.json` |
| 权限全覆盖 | 每个非公开路由都声明权限码依赖，且权限码存在于种子或扩展 manifest |
| 字段可溯源 | 请求/响应字段必须能在 02/03 的列、或本文定义的派生字段（如 `elapsed_ms`）中找到 |
| 示例可执行 | 本文所有 JSON 示例可被 `jsonschema` 按 OpenAPI 校验通过 |
| 错误码封闭 | 代码中抛出的业务码必须在本篇 1.1 或扩展自声明清单内 |

### P1-7 AI 模型接口（前缀 `/api/v1/ai`）

权限：`datahub:ai:model:read` / `datahub:ai:model:write`；响应统一 `{code,message,data,trace_id}`，密钥只回 `api_key_hint`（`****xxxx`）。

| 方法 | 路径 | 说明 |
|---|---|---|
| GET/POST | `/gateways`；PUT/DELETE `/{id}`；POST `/{id}/test` | 网关 CRUD 与连通性测试（rule 模式离线零外呼） |
| GET/POST | `/models`；PUT/DELETE `/{id}`；POST `/{id}/probe` | 模型 CRUD 与探活（失败给出降级模型，连续失败写审计告警） |
| GET/PUT | `/capabilities`；`/capabilities/{cap}` | 能力默认绑定 |
| GET/POST | `/routes`；PUT/DELETE `/routes/{id}` | 场景路由（priority 越小越优先） |
| GET/POST | `/resolve` | 解析链预览（只返回脱敏候选参数） |
| POST | `/chat` | 统一对话入口（默认 `AI_PROVIDER=rule` 返回 503 `AI_PROVIDER_OFFLINE`） |
| GET | `/usage`、`/usage/cost`、`/overview` | 用量明细、按真实命中 model_id 的成本归因与概览 |
| GET/POST/PUT/DELETE | `/quota`、`/prices` | 月度配额（block/warn）与成本价目（0 价必须带 note） |

完整字段与设计见 `datahub-design/13-AI模型模块.md`。

## AI 问数网关补充（P1-2，权限 `datahub:ai:query`）

| 方法 | 路径 | 请求体 | 说明 |
|---|---|---|---|
| POST | `/api/v1/ai/nl2sql` | `{question?, sql?, limit?, intent?, metric_key?}` | 传 `question` 时按 `AI_PROVIDER` 走规则或受控 QueryIR；`intent="explain"` 走口径解释；传 `sql` 走受控只读白名单 SQL（不变） |
| POST | `/api/v1/ai/explain` | `{metric_key?, question?, key?}` | 基于 MetricVersion DSL 返回口径说明，附 `version_hash` / `dsl_hash` / `compiled_hash` |
| POST | `/api/v1/ai/ask` | `{question, session_key?, limit?, intent?, metric_key?}` | 口径类问法或 `intent="explain"` 落 `metric_explain` 意图会话 |

`nl2sql` 问法模式响应 `data` 关键字段：`intent="nl2sql"`、`mode="question"`、`provider`（`rule`/`llm`）、`model_code`、`llm_fallback_rule`、`query_ir`（`metric_key/dimensions/filters/time_range/granularity/limit`）、`metric`、`definition`、`sql`（编译产物，仅展示与审计）、`scope`、`scope_applied`、`columns`、`rows`、`row_count`、`metric_version`、`masks_applied`、`chart_suggestion`。

`explain` 响应 `data`：`intent="metric_explain"`、`provider`、`degraded`、`metric_key`、`metric`、`explanation`、`highlights`、`definition`、`dsl`、`version_hash`、`dsl_hash`、`compiled_hash`、`metric_version`。

业务错误码（HTTP 状态码即真实码，错误码位于 `data.error`）：`422 AI_UNSAFE_QUESTION`（问法注入/越权特征）、`422 AI_IR_FORBIDDEN_SQL`（IR 携带裸 SQL/禁用键/注入片段）、`422 AI_METRIC_NOT_ALLOWED`（未发布或不可见指标）、`422 AI_IR_INVALID_DIMENSION` / `AI_IR_INVALID_FILTER`（维度/过滤字段越界）、`422 NO_METRIC_MATCH`（规则无匹配）、`429 QUOTA_EXCEEDED`（AI 配额超限，不回退）、`404 NOT_FOUND`（口径解释指标不存在或未发布）。

## 事件订阅与 Webhook（P1-3）

权限：查询 `datahub:event:read`；创建/修改/删除/测试/重放 `datahub:event:write`。统一返回壳 `{code:0, data:...}`，错误码见下。

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/events/catalog` | 事件目录（8 类内置事件，`enabled` 状态） |
| GET | `/api/v1/events/subscriptions` | 订阅列表（不含 `secret` 明文，仅 `secret_hint`/`has_secret`） |
| POST | `/api/v1/events/subscriptions` | 新建订阅：`{key, name, target_url, event_types, secret?, headers?, enabled?, timeout_seconds?, max_retries?, retry_base_seconds?}`；`event_types=[]` 表示订阅全部已启用事件；不传 `secret` 自动生成；**仅本响应返回一次明文 `secret`** |
| GET | `/api/v1/events/subscriptions/{id}` | 订阅详情（无 `secret` 明文） |
| PUT | `/api/v1/events/subscriptions/{id}` | 更新订阅；`secret` 留空不修改，`clear_secret=true` 或传非空 `secret` 轮换密钥并一次性返回新明文 |
| DELETE | `/api/v1/events/subscriptions/{id}` | 删除订阅及其投递记录 |
| POST | `/api/v1/events/subscriptions/{id}/test` | 向该订阅强制发送一条 `channel.test` 测试事件 |
| GET | `/api/v1/events/deliveries` | 投递日志列表，支持 `status/event_type/subscription_id/page/page_size` 过滤 |
| GET | `/api/v1/events/deliveries/{id}` | 投递详情（含 `payload` 与最近 20 次 `attempt_log`） |
| POST | `/api/v1/events/deliveries/{id}/replay`（别名 `/retry`） | 重放投递：新建 `replay_of_id` 指向原行的投递记录，原记录保持不变 |

**Webhook 请求头契约**：

- `X-DataHub-Signature: sha256=<hmac_sha256_hex>`：密钥为订阅 `secret`，消息为实际发送的原始请求体字节；订阅方应使用 `hmac.compare_digest` 验签。
- `X-DataHub-Event`：事件类型；`X-DataHub-Delivery`：投递行 ID；`X-DataHub-Event-Id`：领域事件 ID（重放沿用原事件 ID，订阅方需按 `X-DataHub-Event-Id` 幂等去重）；`X-DataHub-Timestamp`：Unix 秒时间戳。
- 请求体 envelope：`{"id": "<event_id>", "type": "<event_type>", "occurred_at": "<iso8601>", "source": "<来源>", "data": {...}}`。

**重试与状态机**：`pending`/`retrying` → `delivering` → `succeeded` / `failed`（或 `canceled`）。`max_retries` 默认 3（总尝试次数 `1 + max_retries`），第 n 次失败后等待 `retry_base_seconds * 2^(n-1)` 秒（默认 2/4/8s）。HTTP 2xx 视为成功，其余状态码或超时/网络异常均触发重试。

**错误码**：`INVALID_WEBHOOK_URL`（非 http/https 或内嵌账密 URL，422）、`INVALID_EVENT_TYPE`（未登记或已停用事件类型，422）、`INVALID_HEADER`（非法头或覆盖保留头，422）、`CONFLICT`（订阅 `key` 重复，409）、`SUBSCRIPTION_DELETED` / `SUBSCRIPTION_DISABLED`（重放时原订阅不存在或已停用，422）、`NOT_FOUND`（404）。

## 异步导出与大数据下载（P1-4）

权限：`datahub:export:read`（查询/签发下载链接）、`datahub:export:write`（创建/重试）；下载令牌兑换仅需登录且校验属主。统一返回壳 `{code:0, data:...}`。

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/v1/exports` | 创建导出任务：`{target_type: metric\|dataset, target_key, format: csv\|xlsx(excel)\|parquet, dimensions?, filters?, time_range?, granularity?, order_by?, version?, limit?}`；创建时校验资源 ACL 与口径，默认 `limit=min(200000, EXPORT_MAX_ROWS)` |
| GET | `/api/v1/exports` | 本人任务列表，支持 `status/page/page_size` |
| GET | `/api/v1/exports/{job_id}` | 本人任务详情（含 `status`、`row_count`、`file_size`、`file_sha256`、`object_key`、`columns`、`masks_applied`、`error_message`） |
| POST | `/api/v1/exports/{job_id}/download-url` | 为 `succeeded` 且未过保留期的本人任务签发一次性令牌，返回 `{url, stream_url, expires_at, expires_in, one_time:true, ...}` |
| GET | `/api/v1/exports/download/{token}` | 核销一次性令牌后 302 跳转 MinIO 预签名 URL；`?stream=1` 直接流式返回文件内容（含 `Content-Disposition`） |
| POST | `/api/v1/exports/{job_id}/retry` | 重排 `failed`/`expired` 任务 |
| POST | `/api/v1/data-service/exports/{export_id}/download-url` | API Key（`X-API-Key` 或 `Bearer`）鉴权，按 Key 属主签发上述一次性下载链接；`?stream=1` 返回流式链接 |

**状态机**：`pending` → `running` → `succeeded` / `failed`；`succeeded` 到期后由 worker 清理对象转 `expired`。每用户排队/执行中任务上限 `EXPORT_MAX_ACTIVE_PER_USER`（默认 5）。

**错误码**：`EXPORT_FORMAT_INVALID`（422）、`EXPORT_TARGET_INVALID`（422）、`EXPORT_LIMIT_INVALID`（422）、`EXPORT_BUSY`（429）、`EXPORT_NOT_READY`（422）、`EXPORT_RETRY_STATE`（422）、`EXPORT_FORBIDDEN`（403）、`EXPORT_LINK_USED`（410）、`EXPORT_LINK_EXPIRED`（410）、`EXPORT_FILE_EXPIRED`（410）、`EXPORT_FILE_GONE`（410）、`EXPORT_OWNER_DISABLED`（403）、`EXPORT_QUERY_INVALID`（422）、`SCOPE_DIMENSION_MISSING`（403）、`NOT_FOUND`（404）。

## 实时 CDC 链路（P1-6）

权限：`datahub:source:read`（查询流状态）、`datahub:source:write`（重置断点、创建/修改 `mode=cdc` 同步任务）；统一返回壳 `{code:0, data:...}`。

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/cdc/streams` | 流状态列表，支持 `source_key` / `status` 过滤；返回 `{items, summary}`，`summary` 含 `total/running/reconnecting/stopped/error/healthy` 计数 |
| GET | `/api/v1/cdc/streams/{job_key}` | 单个 CDC 任务流状态（含 `job_key/job_name/source_key/source_type/mode/enabled/transport`、`state{status,healthy,checkpoint,has_checkpoint,events_total,events_applied,deletes_applied,last_event_at,last_batch_at,last_heartbeat_at,heartbeat_age_seconds,lag_seconds,reconnects,last_error,started_at,updated_at,last_ads_refresh_at,last_ads_refresh_ok,last_ads_refresh_ms,last_ads_refresh_error}`）；非 CDC 任务 422 `CDC_JOB_INVALID` |
| POST | `/api/v1/cdc/streams/{job_key}/reset-checkpoint` | 重置断点（清空 `cdc_stream_state` 的 checkpoint 与计数，审计 `job.cdc.reset_checkpoint`）；非 cdc 任务 422 `CDC_JOB_INVALID`；任务 `enabled=true` 或状态活跃 409 `CDC_RUNNING`；不存在 404 |

**状态机**：`pending`（未启动）→ `running`（监听中，心跳 ≤15s 视为 `healthy=true`）⇄ `reconnecting`（连接中断，指数退避 2s→30s 重连，`reconnects+1`）→ `stopped`（任务停用或线程退出）；`last_error` 记录最近一次错误。

**写入语义**：INSERT/UPDATE 走 ReplacingMergeTree（`datahub_ods.* FINAL` 立即可查）；源端 DELETE 通过 `ALTER TABLE ... DELETE ... SETTINGS mutations_sync=1` 同步删除。每批落库后按去抖动刷新 ADS（`last_ads_refresh_ok/at/ms/error`）。

**错误码**：`CDC_JOB_INVALID`（非 `mode=cdc` 任务，422）、`CDC_RUNNING`（任务启用中或流活跃不可重置断点，409）、`NOT_FOUND`（404）、`FORBIDDEN`（无权限，403）。
