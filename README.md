# Cenkor DataHub · 制造业私有化数据中台

**面向制造业的私有化数据中台**：把 ERP / MES / QMS / WMS / 设备等系统的数据，变成
统一口径、可追溯、可复用的指标与服务。

底层是「**开源核心 + 可装卸商业扩展**」架构（FastAPI + Vue 3 + PostgreSQL + ClickHouse +
MinIO + Dagster + dbt），核心平台可独立部署、不依赖任何商业扩展；语义治理、指标引擎、
看板工坊、AI 问数等以扩展形式按需安装。

> 生产部署（本机方案）：宝塔面板，见 [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) · [docs/DEPLOY-GUIDE.md](docs/DEPLOY-GUIDE.md)
> 详细设计文档集：[`datahub-design/`](datahub-design/)（13 份，v1.1）
> 当前版本：[`VERSION`](VERSION)（`0.2.0`），变更记录见 [`CHANGELOG.md`](CHANGELOG.md)

| 项 | 值 |
|----|---|
| **类型** | 宿主机 + 宝塔托管（Docker Compose / 原生 systemd / Helm 为**可选交付路径**） |
| **服务** | 宝塔 Python 项目 + 宿主机 PostgreSQL 16 / ClickHouse 24.8 / MinIO + 宝塔 nginx 静态 dist |
| **调度** | Dagster（scheduler + worker）+ dbt（ODS → DWD → DWS → ADS） |
| **前端** | Vue 3 + Vite + ECharts |
| **后端** | Python 3.12 + FastAPI + SQLAlchemy 2.0 + Alembic |

📖 **部署手册**：[`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md)（三形态速查） · [`docs/DEPLOY-GUIDE.md`](docs/DEPLOY-GUIDE.md)（逐步教程）
🧭 **升级与回滚**：[`docs/UPGRADE-ROLLBACK.md`](docs/UPGRADE-ROLLBACK.md)
❓ **常见问题**：[`docs/FAQ.md`](docs/FAQ.md)
📘 **系统功能说明书**：[`docs/DataHub系统功能说明书.md`](docs/DataHub系统功能说明书.md)（41 个菜单页逐页说明 + 44 张截图）
🧩 **扩展与双仓边界**：[`datahub-design/10-扩展宿主与双仓边界.md`](datahub-design/10-扩展宿主与双仓边界.md)
📦 **版本与发布**：[`docs/RELEASE.md`](docs/RELEASE.md) · [`CHANGELOG.md`](CHANGELOG.md)

## 界面预览

> 新版宿主界面（v0.2.0 · Calm Precision 精密控制台）；设计规范与组件约定见 [`frontend/DESIGN.md`](frontend/DESIGN.md)，验收记录见 [`docs/FE-ACCEPTANCE.md`](docs/FE-ACCEPTANCE.md)。

| 登录（双栏品牌展示） | 首页概览（16 项自检 · KPI · 产量趋势） |
|---|---|
| ![登录](docs/screenshots/login.png) | ![首页概览](docs/screenshots/home.png) |

| 数据源详情（4 Tabs · 同步任务 · 实时 CDC 监控） | 用户与角色 |
|---|---|
| ![数据源详情](docs/screenshots/source_detail.png) | ![用户与角色](docs/screenshots/users.png) |

**暗色主题（仅宿主页面）**

<img src="docs/screenshots/home_dark.png" alt="首页概览 · 暗色主题" width="760" />

> 暗色主题仅作用于宿主页面与壳层；闭源扩展页当前保持浅色（宿主对插件路由强制 `data-theme="light"`），扩展改用 `var(--primary)`/`--dh-*` 令牌后可统一跟随。

## 能力概览

- **数据接入**：数据源 / 连接 / 同步任务管理，覆盖常见关系型数据库、消息队列与对象存储连接器
- **分层建模**：ODS / DWD / DWS / ADS 四层数仓，dbt 模型与 TTL / 增量策略
- **指标与服务**：统一指标口径、语义检索与受控查询、数据服务接口（商业扩展按需安装）
- **治理与质量**：血缘、质量规则、资产目录、权限脱敏与审计
- **可视化与 AI**：看板工坊、制造业指标包、AI 问数、企业增强（商业扩展按需安装）
- **平台底座**：RBAC 权限、审计日志、限流与登录锁定、通知通道、Prometheus 指标与告警、三形态部署与 16 项部署自检、扩展宿主与独立迁移链

## 模块

- **backend** — FastAPI 服务、Alembic 核心迁移链、Dagster 调度/worker、扩展宿主
- **frontend** — Vue 3 管理台（登录 / 首页自检 / 数据源 / 扩展管理 / 用户与角色 / 账号设置 / 关于）
- **dbt** — dbt 项目与示范模型（DWD / DWS / ADS）
- **deploy** — `baota` / `docker` / `native` / `helm` / `ha` / `shared`（自检与环境变量模板）
- **scripts** — 发布、迁移图校验、双仓门禁、演示数据、冒烟与容量压测脚本
- **datahub-design** — 详细设计文档集（13 份）
- **商业扩展（不在本仓库）** — 通过 Hub 安装到 `backend/extensions/<key>/`，闭源目录被 `.gitignore` 排除：
  `metric-engine`、`governance`、`manufacturing-metrics`、`dashboard-studio`、`ai-query`、`data-service`、`enterprise`、
  `data-standard`、`data-modeling`、`data-dev`、`orchestration`

## 快速启动（开发）

> 仅用于**本地开发机**；服务器部署请用下面的「生产部署（宝塔面板）」。
> 端口约定（已按现场实测避让）：API **8610**、Dagster **8611**、ClickHouse HTTP **8123** / native **9110**、MinIO **9020/9021**。

```bash
# 1) 最小中间件栈（PG + ClickHouse）
docker compose -f deploy/docker/docker-compose.dev.yml up -d

# 2) 后端
python3.12 -m venv .venv && . .venv/bin/activate
pip install -r backend/requirements.txt
cp backend/.env.example backend/.env        # 按现场修改 DB_URL / ClickHouse / MinIO / APP_SECRET_KEY
uvicorn app.main:app --app-dir backend --reload --port 8610
curl 127.0.0.1:8610/api/v1/health

# 3) 前端
cd frontend
npm install
npm run dev            # http://localhost:5173，/api 与 /api/ws 代理到 127.0.0.1:8610
```

前端构建命令：

```bash
npm run build          # 产物 dist/，并写入 dist/VERSION 与 dist/build-info.json
npm run build:plugins  # 生成 dist/.app-assets/<key>/plugin.js
npm run check:assets   # 校验插件资源；可加 --url=http://host 做线上断言
```

> 首次部署需初始化管理员（**不写死默认口令**）：
> `python scripts/create_admin.py --username admin`（交互输入密码）或加 `--password '...'`。
> 后端启动时会自动执行核心迁移；**扩展迁移由扩展宿主在启用扩展时自动执行**，不要用 CLI 手动跑扩展迁移。

## 生产部署（宝塔面板）

> **本机生产就是这条路径：宿主机 + 宝塔，不使用 Docker。**
> 从零开始的逐步操作（含每个 `.env` 变量怎么填、ClickHouse / MinIO 安装、站点反代）见
> **[docs/DEPLOY-GUIDE.md](docs/DEPLOY-GUIDE.md)** 与 **[deploy/baota/README.md](deploy/baota/README.md)**。

| 组件 | 位置 | 端口 |
|---|---|---|
| 后端 FastAPI | 宝塔 Python 项目 `datahub`（用户 `www`） | `127.0.0.1:8610` |
| PostgreSQL 16 | 面板软件商店安装 | `127.0.0.1:5432` |
| ClickHouse 24.8 | 官方源安装 | HTTP `8123` / native `9110` |
| MinIO | 宿主机二进制 + systemd | API `9020` / 控制台 `9021` |
| 调度 / worker | systemd `datahub-scheduler` / `datahub-worker`（用户 `www`） | Dagster `8611` |
| 实时 CDC 监听 | systemd `datahub-cdc-listener`（用户 `www`，P1-6） | — |
| 前端 | 宝塔 Nginx 直接 serve `frontend/dist` | 80 / 443 |

### 部署 8 步

**第 1 步 · 面板装软件**：软件商店安装 Nginx、PostgreSQL 16、Node 20/22；
ClickHouse 24.8 与 MinIO 按 [部署教程 §2.2](docs/DEPLOY-GUIDE.md) 安装（MinIO 用二进制 + systemd）。

**第 2 步 · 拉代码 + Python 环境 + 装依赖**：

```bash
cd /www/wwwroot && sudo -u www git clone <你的仓库地址> datahub
sudo chown -R www:www /www/wwwroot/datahub
# 宝塔 → Python 项目 → 环境管理，创建 3.12 环境 datahub
/www/server/pyporject_evn/datahub/bin/pip install -r /www/wwwroot/datahub/backend/requirements.txt
```

**第 3 步 · 复制并修改 `backend/.env`**：

```bash
cd /www/wwwroot/datahub
cp deploy/shared/.env.example backend/.env
# 按 docs/DEPLOYMENT.md §1.1 填写 DB_URL / ClickHouse / MinIO / APP_SECRET_KEY 等
chown www:www backend/.env && chmod 600 backend/.env
```

生成随机密钥：`openssl rand -base64 48 | tr -dc 'A-Za-z0-9' | cut -c1-28`
（`APP_SECRET_KEY` 同时是 JWT 与数据源凭据加密的派生源，**换值等于全量凭据失效**）。

**第 4 步 · 建库与账号**：按 [docs/DEPLOYMENT.md §2.2](docs/DEPLOYMENT.md) 建 PostgreSQL 库/账号、
ClickHouse 四层库（ODS / DWD / DWS / ADS）与 MinIO 桶（`datahub-lake` / `datahub-backup`）。

**第 5 步 · 迁移与管理员**：

```bash
PY=/www/server/pyporject_evn/datahub/bin/python3
cd /www/wwwroot/datahub/backend
sudo -u www $PY -m alembic -c migration/alembic.ini upgrade head
sudo -u www $PY ../scripts/create_admin.py --username admin    # 交互输入密码
```

**第 6 步 · API 托管 + 调度 worker**：宝塔新建 Python 项目 `datahub`（路径 `backend`、Python 3.12、
启动方式 `uvicorn`、启动文件 `app.main:app`、端口 `8610`、运行用户 `www`、开机自启/进程守护均开启）；
调度、worker 与实时 CDC 监听进程按 [deploy/baota/README.md](deploy/baota/README.md) 安装 systemd unit（`datahub-scheduler` / `datahub-worker` / `datahub-cdc-listener`）。

> ⛔ **禁止** `kill` / `nohup` / `setsid` 手动起停 API。重启 = 面板「重启」→ 等宝塔自愈。
> **不要加 `--workers`**：启动时会执行数据库迁移，多 worker 会并发迁移。

**第 7 步 · 构建前端 + 建站**：

```bash
cd /www/wwwroot/datahub/frontend
sudo -u www npm ci
sudo -u www npm run build
sudo -u www npm run build:plugins
```

宝塔新建站点 → 根目录指向 `frontend/dist` → 纯静态；伪静态粘贴 `deploy/baota/rewrite.conf`
（必须包含 `/api/` 反代、`/api/ws` WebSocket、`/.app-assets/` 插件资源、`try_files ... /index.html`）；
申请 Let's Encrypt 证书并强制 HTTPS。

**第 8 步 · 16 项自检**：

```bash
cd /www/wwwroot/datahub
bash deploy/shared/post-deploy-check.sh --form baota --url http://<域名>
# RESULT: PASS 16/16 form=baota
```

📖 **每一步的字段、SQL、报错处理、验收清单 → [docs/DEPLOY-GUIDE.md](docs/DEPLOY-GUIDE.md)**
📖 **三形态速查 / 端口台账 / 自检清单 → [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)**

其他部署模式（交付 / 换环境时用）：

| 模式 | 入口 | 文档 |
|------|------|------|
| Docker Compose（演示 / 交付） | `deploy/docker/docker-compose.yml` | [`docs/DEPLOYMENT.md §3`](docs/DEPLOYMENT.md) |
| 原生 systemd | `sudo bash deploy/native/install.sh --data-dir /opt/datahub` | [`docs/DEPLOYMENT.md §4`](docs/DEPLOYMENT.md) |
| Kubernetes Helm | `deploy/helm/datahub/` | [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md) |
| 高可用模板（PG 主从 / CH 副本 / MinIO 分布式） | `deploy/ha/` | [`deploy/ha/README.md`](deploy/ha/README.md) |

## 扩展（商业应用）

扩展放在 `backend/extensions/<key>/`，含 `manifest.json`（`manifest_version: 2`）、`VERSION`、`backend/`、
`frontend/plugin.js`。状态机：`installed` → `enabled` → `disabled`；失败为 `failed` 且**不会自动重试**，
修复后用 `POST /api/v1/extensions/<key>/enable` 重新启用。扩展迁移由扩展宿主在启用时自动执行。

商业扩展源码位于独立私有仓，**不在本仓库**；本仓库 `.gitignore` 已排除所有闭源扩展目录与安装产物。

### 扩展授权（license）

`manifest.json` 的 `license_required: true` 不是装饰字段：扩展宿主在**加载**与**启用**两个环节都会校验本机授权记录，
没有记录的商业扩展被置为 `failed` 并拒绝启用，接口返回 `402 LICENSE_REQUIRED`。

授权记录只有三个来源，统一落在 `app_setting`（键 `license.ext.<app_key>`）：

| 来源 | 触发方式 | 记录状态 |
| --- | --- | --- |
| Hub 免费包安装 | 应用市场一键安装（无需授权码） | `free` |
| Hub 付费包安装 | 应用市场安装 + 授权码，向 `/api/v1/store/licenses/{key}/activate` 换取签名凭证 | `active`（带 `expires_at`） |
| 手工补授权 | `POST /api/v1/market/licenses/activate` | `active` |

判定顺序：有效授权记录 → 放行；`license_required: false`（开源核心自带）→ 放行；其余一律拒绝。
因此**手工把闭源扩展目录拷进 `backend/extensions/` 不会生效**，必须走应用市场安装——
这正是挡「付费包转手」的那一刀。

授权闸门上线前已经 `enabled` 的扩展写入 `status: grandfathered` 宽限记录，不打断在跑的业务；
新装、重新启用一律要求正规来源。全部扩展的授权状态见 `GET /api/v1/market/licenses`。


## 数据库

- **PostgreSQL 16**：元数据库与核心业务表（生产与 CI 均以此为准）
- **ClickHouse 24.8**：分析查询与四层数仓（ODS / DWD / DWS / ADS）
- **MinIO**：数据湖与备份对象存储（`datahub-lake` / `datahub-backup`）
- 核心迁移链位于 `backend/migration/versions/core/`，要求单 head；扩展各自维护独立迁移链
- 迁移图校验：`python scripts/check-migration-graph.py --core`

## 备份

备份脚本位于 `deploy/baota/backup/`：

```bash
bash deploy/baota/backup/backup_all.sh        # PostgreSQL + ClickHouse + MinIO
bash deploy/baota/backup/backup_offsite.sh    # 异地上传到 S3 兼容存储（tar.gz + sha256 + manifest）
```

systemd 定时：`deploy/baota/backup/datahub-backup.service` + `datahub-backup.timer`。

## 发布

```bash
bash scripts/release.sh 0.2.1 --notes "本次变更说明"   # 同步 VERSION / frontend/package.json / CHANGELOG
bash scripts/make_release.sh                          # → dist-release/v<version>/（含 SHA256SUMS、RELEASE.json）
git add -A && git commit -m "release: v0.2.1"
git tag v0.2.1 && git push --follow-tags              # 触发 CI + GitHub Release
```

推 `v*` tag 后 GitHub Actions 会自动跑门禁、单测、前端构建、生成交付包并创建 GitHub Release
（正文取 CHANGELOG 对应版本条目，附件为全部交付包）。详见 [`docs/RELEASE.md`](docs/RELEASE.md)。

## 开源许可

本项目基于 [MIT License](LICENSE) 开源，版权归 **李可乐** 所有（© 2026）。

你可以自由地使用、复制、修改、合并、发布、分发、再许可及销售本软件，
**包括用于商业目的**，唯一条件是保留上述版权声明与许可声明。

### 适用范围

本许可仅覆盖**本仓库内 git 跟踪的内容**（`backend/`、`frontend/`、`dbt/`、`scripts/`、`deploy/`、文档等）。

以下模块**不在本仓库内，不适用本许可**，需单独授权：

- 商业扩展：`metric-engine`、`governance`、`manufacturing-metrics`、`dashboard-studio`、`ai-query`、`data-service`、`enterprise`、
  `data-standard`、`data-modeling`、`data-dev`、`orchestration`
- 任何通过 Hub 安装到 `backend/extensions/` 的闭源扩展产物

如果你拿到的是「开源核心 + 商业扩展」的混合部署，请不要把根目录的 `LICENSE`
理解为对全部目录的授权。

本软件按「原样」提供，不作任何明示或暗示的担保，详见 [LICENSE](LICENSE)。

## AI 模型模块（P1-7）

内置统一 AI 网关/模型/能力/场景路由/用量/配额/成本框架（`model.code` 与真实 `model_id` 分离，Fernet 密钥加密，4+1 级解析链，参数白名单，主备故障转移与探活降级，月度 block/warn 配额与按命中模型计价）。默认 `AI_PROVIDER=rule` 纯离线、零外网模型请求，升级老部署零配置可用。

### 受控 AI 问数与口径解释（P1-2）

AI 问数支持 `rule`（默认离线规则）与 `llm`（受控 QueryIR JSON，严禁裸 SQL，统一由 metric-engine 编译并强制注入 RowScope）双模式；未登记指标/维度、SQL 注入与越权问法 422 拒绝，配额 429 绝不回退。新增 `POST /api/v1/ai/explain` 基于指标版本 DSL 输出口径说明与 `version_hash`，LLM 故障自动降级 DSL 原文。验收：`scripts/smoke_ai.py`。

- 初始化模型 key 模板：`python scripts/seed_ai_models.py --base-url <网关地址> [--api-key ...]`（业务默认含 `default-chat`/`reasoning-chat`/`fast-chat`/`embedding`/`rerank`/`vision`）。
- 管理界面：`ai-query` 扩展提供「AI 模型与用量」页（`/ai/models`）；接口与配置详见 `datahub-design/13-AI模型模块.md`。

## 事件订阅与 Webhook（P1-3）

内置通用领域事件目录（`metric.published`、`dataset.pinned`、`dashboard.published`、`quality.failed`、`sync.completed`、`sync.failed`、`alert.triggered`、`channel.test`）与 Webhook 订阅投递：

- **订阅管理**：`/api/v1/events/subscriptions` CRUD；`secret` 使用 Fernet 加密落库，仅在创建/轮换响应一次性返回明文，列表/详情只回 `secret_hint`；自定义请求头禁止覆盖 `X-DataHub-*` 与 `Host` 等保留头。
- **签名验签**：每个请求携带 `X-DataHub-Signature: sha256=<hex>`（对实际发送的原始 body 字节做 HMAC-SHA256），另带 `X-DataHub-Event`、`X-DataHub-Delivery`、`X-DataHub-Event-Id`、`X-DataHub-Timestamp`。
- **异步可靠投递**：业务提交后仅写 outbox 表 `event_delivery`（不阻塞请求），由 `datahub-worker` 内投递泵异步执行；失败按 `retry_base_seconds * 2^(n-1)` 指数退避重试（默认基数 2s，重试 3 次即 2s/4s/8s），耗尽进入 `failed`；`POST /api/v1/events/deliveries/{id}/replay` 生成新投递行重放且不篡改原日志；进程崩溃后 `delivering` 超 120s 自动回收重投。
- **管理界面**：「事件订阅」页（`/events`，由 `ai-query` 插件前端注册，权限 `datahub:event:read`）。
- **验收**：`python scripts/smoke_events.py --user smoke_admin --password ...`（20 项判据，含真实发布指标触发、HMAC 验签、2/4/8s 退避、重放与密钥轮换）。

## 异步导出与大数据下载（P1-4）

基于 `export_job` 表提供大数据集异步导出，指标查询不再受同步 HTTP 响应体限制：

- **格式与落盘**：支持 `csv` / `xlsx`（`excel` 别名）/ `parquet`，由 `datahub-worker` 内守护线程 `export-job-pump` 分批（默认 5000 行/页）执行，结果写 MinIO `datahub-lake/exports/YYYY/MM/DD/<job_no>.<fmt>`，记录文件大小与 SHA256。
- **权限继承**：创建时即校验 `check_resource` 与口径编译；后台按导出属主快照重建权限上下文，完整继承行级维度范围 `user_dimension_scope` 与列级脱敏 `column_mask_rule`（与在线 `query_metric` 逐行一致）。
- **一次性下载**：`POST /api/v1/exports/{id}/download-url` 签发一次性令牌（默认 300s，仅存 SHA256），`GET /api/v1/exports/download/{token}` 核销后 302 跳转 MinIO 预签名地址；`?stream=1` 由 API 流式直出。严格属主隔离：他人任务详情/签发/兑换均返回 403 `EXPORT_FORBIDDEN`，且不消耗属主令牌。
- **API Key 对接**：`POST /api/v1/data-service/exports/{export_id}/download-url` 支持 `X-API-Key` / `Bearer`，按 Key 属主签发下载链接。
- **生命周期**：文件保留 `EXPORT_RETENTION_HOURS`（默认 24h），到期由 worker 清理 MinIO 对象并置 `status=expired`；`failed`/`expired` 任务可 `POST /api/v1/exports/{id}/retry` 重排；卡在 `running` 超 `EXPORT_STALE_MINUTES` 自动回收。
- **管理界面**：「异步导出」页（`/exports`，由 `data-service` 插件前端注册，权限 `datahub:export:read` / `datahub:export:write`）。
- **验收**：`python scripts/smoke_exports.py --user smoke_admin --password ...`（32 项判据，含 20 万行 CSV 与在线查询 20 万行逐行比对、XLSX/Parquet、越权 403、脱敏、API Key 与过期清理）。

## 实时 CDC 链路（P1-6）

支持 `sync_job.mode=cdc` 的源库变更实时同步，源库单行变更 ≤10s 可在 `datahub_ods.* FINAL` 与 ADS 可查：

- **宝塔 / 原生形态**：自研监听进程 `python -m app.cdc.listener`（systemd 单元 `datahub-cdc-listener`，用户 `www`，`Restart=always`）。每 3s 扫描已启用 `mode=cdc` 的任务并维持每任务一个监听线程（PG advisory lock 防多实例重复消费）；MySQL 源用 `pymysqlreplication` 读取 binlog ROW 事件，PostgreSQL 源用 `test_decoding` 逻辑复制，按事件边界成批写入 ClickHouse ODS（INSERT/UPDATE 走 ReplacingMergeTree，DELETE 走 `ALTER TABLE ... DELETE` 同步 mutation），断线自动指数退避重连并按已保存位点续传（不丢不重）。
- **Docker 形态**：`deploy/docker/docker-compose.airbyte.yml` 提供 Redpanda（Kafka 兼容）+ Debezium Server（profile `cdc-mysql` / `cdc-pg`），把 binlog/WAL 变更以 Debezium envelope 写入 topic `<CDC_TOPIC_PREFIX>.<db>.<table>`；叠加 `deploy/docker/docker-compose.cdc.yml` 运行 `cdc-listener` 容器，用 Kafka 数据源（`source_table` = topic 名）消费写入 ODS。
- **配置与监控**：数据源详情页新增「实时 CDC 监控」卡片（状态、事件数、延迟、重连次数、实时/断点、看板刷新、启用/停用/重置断点）与「新建同步任务」表单（`mode=cdc` 时禁用 cron）；`GET /api/v1/cdc/streams`、`GET /api/v1/cdc/streams/{job_key}`、`POST /api/v1/cdc/streams/{job_key}/reset-checkpoint`。
- **ADS 刷新**：监听进程每批写入后去抖动（默认 0.3s，最小间隔 1s）触发 `dbt run` 刷新 DWD/ADS，并在流状态里记录 `last_ads_refresh_ok/at/ms/error`。
- **配置项**：`CDC_ENABLED`、`CDC_REFRESH_JOBS_SECONDS`、`CDC_POLL_INTERVAL_SECONDS`、`CDC_RECONNECT_BACKOFF_SECONDS`、`CDC_RECONNECT_MAX_BACKOFF_SECONDS`、`CDC_STREAM_STALE_SECONDS`、`CDC_MYSQL_SERVER_ID_BASE`、`CDC_ADS_REFRESH_ENABLED`、`CDC_ADS_DEBOUNCE_SECONDS`、`CDC_ADS_MIN_INTERVAL_SECONDS`、`CDC_DBT_TIMEOUT_SECONDS`（见 `backend/.env.example`）。
- **验收**：`scripts/smoke_cdc.py`（32 项：状态机/API/错误码/审计/清理）与 `scripts/smoke_cdc_e2e.py`（16 项：源库 INSERT/UPDATE/DELETE ≤10s 落 ODS FINAL 与 ADS、断线重连不丢不重、ADS 回落基线）；单测 `backend/tests/test_cdc.py`。
