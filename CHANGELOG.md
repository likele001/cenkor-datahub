# Changelog

## [0.4.0] - 2026-12-27

### Added
- 扩展授权闸门（license）：把 manifest.license_required 从标记变为运行时校验，加载/启用双环节判定 app_setting(license.ext.<key>)；无记录的商业扩展置 failed 并返回 402 LICENSE_REQUIRED；存量 enabled 扩展写 grandfathered 宽限不打断业务；内置每日到期巡检 watchdog（30 天内到期告警）。
- market.py 新增授权激活/查询端点：/market/licenses、/store/licenses/{key}/activate、/market/licenses/activate。
- 新增主数据只读接口 backend/app/api/v1/master_data.py 并注册路由。
- config.py 新增 FRONTEND_ASSETS_DIR 与 frontend_assets_path（扩展前端产物发布目录）。
- 前端首页概览大改版：近 7 日无产量时回退展示最近有数据日期并标注实际范围；新增 HomeTrendChart 趋势图组件与 api/home.ts。
- 扩展页展示扩展授权状态（license_required / grant），extensions.ts 新增授权接口封装。
- 新增 docs/DataHub系统功能说明书.md（41 个菜单页逐页说明 + 44 张截图）。
- 新增 scripts/sync_plugin_assets.sh 插件产物同步脚本。

### Changed
- README 补充扩展授权（license）章节，商业扩展清单新增 data-standard/data-modeling/data-dev/orchestration。

### Fixed
- .gitignore 排除本地备份目录（backups/、dist.bak-*、*.bak-*）与 docs/screenshots，避免 154MB 构建备份误入交付包。

## [0.3.0] - 2026-12-25

### Added
- 前端 UI 重设计（Phase 1~7）：设计令牌与五层样式、分组图标侧边栏（折叠/移动抽屉/面包屑/用户下拉）、21 个 `Dh*` 组件原语、暗色主题、自托管 Inter / JetBrains Mono 字体、响应式与可访问性（宽表横向滚动与首列吸附、44px 触控、键盘焦点闭环）
- 文档与许可：按 cenkor-admin 规范重写 README、新增 MIT LICENSE、补充 `frontend/DESIGN.md` 与 UI 验收记录
- 生产密钥加固：`APP_ENV=prod` 下弱 `APP_SECRET_KEY` 拒绝启动，安装脚本首次部署自动生成 48+ 位随机密钥；FAQ 增至 38 条

### Changed
- 扩展页面路由统一挂载到主布局（大屏 `/screen/:key` 保持全屏），扩展页恢复侧边栏与顶栏
- 修正 docs 内指向 `datahub-design` 的相对路径层级

### Fixed
- 修复 `/ext/*`、`/ai`、`/ai/models`、`/events`、`/exports`、`/enterprise` 等扩展页面缺少侧边栏/顶栏的问题

## [0.2.0] - 2026-12-24

### Added
- C-01 可观测性：Prometheus 文本指标 `/metrics`（HTTP 延迟/错误率、任务运行、队列、PG/CH/MinIO 探活、进程与磁盘），内网或 Token 访问控制
- C-02 同步任务告警：失败/恢复通知、静默窗与 `sync_alert` 记录，支持 Webhook / 多通道投递
- C-03 安全基线：登录失败锁定、密码复杂度校验、登录/查询/市场限流
- C-03 补充（生产密钥加固）：`APP_ENV=prod` 下弱 `APP_SECRET_KEY`（为空 / 示例占位值 / 短于 48 位）由 API、worker、cdc-listener 启动时直接拒绝；`deploy/native/install.sh` 与宝塔安装步骤改为首次部署自动生成 48+ 位随机密钥；FAQ 新增第 38 条处置说明
- C-05 数据接入 CRUD：数据源/连接/同步任务管理接口与前端页面
- C-06 任务中心：运行记录、手动触发、重试与状态筛选
- C-07~C-09 连接器扩展：Kafka、Oracle、达梦、金仓、GaussDB、S3、OSS 等；ODS 写入与 TTL 修复
- C-10 通知通道框架：`notify_channel` 表与迁移、Webhook / 邮件 / 企业微信 / 飞书 / 短信五类适配器、模板变量、测试发送接口与前端管理页
- C-11 数据源接入体验补齐：连接表单、字段映射向导与类型检查修复
- C-12 前端体验：全局搜索（数据源/任务/指标/资产）、暗色主题持久化、中/英 i18n、移动端抽屉与响应式适配
- C-13 高可用与容量：异地备份上传（tar.gz + sha256 + manifest 到 S3 兼容存储）、PG 主从与切换演练脚本、ClickHouse 副本模板与校验脚本、MinIO 分布式编排与校验脚本、Docker Compose 2C2G/4C8G 生产档、K8s Helm Chart、容量压测脚本与 2C2G 实测报告
- C-14 版本与发布：语义化版本 0.2.0、CHANGELOG 按版本维护、发布流程文档、交付包 `RELEASE.json` 与 SHA256 校验、release tag 校验脚本、发布 CI 工作流

### Changed
- 迁移链按核心/扩展物理隔离，核心单 head（当前 `20261223_1300_notify_channel`），扩展各自独立单 head
- 核心 `VERSION` 升级为 `0.2.0`，前端 `dist/VERSION` 与包版本保持一致（CHK-15）
- 升级/回滚演练脚本与记录更新到 vm43（2026-12-24）

### Notes
- 4C8G 容量报告为基于 2C2G 实测的外推预估，交付 4C8G 环境后按 `docs/reports/capacity-4c8g.md` 复测
- ClickHouse 副本与 MinIO 分布式已提供模板/编排与目标机校验脚本，未在 2C2G 验证机拉起多节点实机集群

## [0.1.0] - 2026-12-21

### Added
- M0-01 仓库骨架：`backend/`、`frontend/`(待建)、`models/`(待建)、`deploy/`、`scripts/`
- M0-03（部分）FastAPI 入口、统一配置、统一响应包、`/api/v1/health`、`/api/v1/health/deep`（16 项自检占位）
- M0-04 alembic 迁移链：`backend/migration/`（`alembic.ini`、`env.py`、`versions/core/20261221_1000_core_baseline.py`），
  落 02 篇 15 张基础表 + 内置角色/权限种子；`app/db.py`；`scripts/check-migration-graph.py`
- CHK-03 落地：PG 可连 + 核心链单 head + 库内版本与 head 一致
- M0-05 权限与鉴权：`/api/v1/auth/{login,logout,me,password}`（JWT HS256 + argon2id + jti 黑名单）、
  `/api/v1/users`、`/api/v1/roles`、`/api/v1/roles/{code}/permissions`、权限依赖 `require_permission`、
  `scripts/create_admin.py`；迁移 `20261221_1100_rbac_full` 补齐 07 篇 19 个权限码与默认角色授权；
  `/api/v1/metrics` 占位路由（未授权 403 FORBIDDEN，已授权 503 EXTENSION_DISABLED）
- M0-06 扩展宿主：`app/extension/{manifest,hookspec,loader,standalone}.py`、`/api/v1/extensions` 管理接口
  （列表/上传安装/启用/停用/卸载/健康）；manifest v2 校验、磁盘与 `ext_registry` 对账、依赖拓扑与
  `DEPENDENCY_UNMET`、钩子按序调用与失败隔离、权限点注入并补授 admin、`/api/extensions/{key}` 路由热挂/卸载、
  禁用态兜底 403 `EXTENSION_DISABLED`；CHK-04 落地（loaded == registry_enabled）
- 验收通过：EXT-1/EXT-2/EXT-4/EXT-6/EXT-7（含重启期失败隔离与热更新同 key 路由不重复）
- M0-07 Connector SDK：`app/connector/{base,registry,typemap,selftest}.py` + 5 个内置连接器
  `builtin/{mysql,postgres,rest_api,csv_connector,excel_connector}.py`（full/incremental/cdc 按规格）；
  类型映射表（MySQL/PG → ClickHouse）、错误码映射、`python -m app.connector.selftest` 自检 CLI；
  `requirements.txt` 增补 `cryptography>=42`
- 验收通过：mysql / postgres / rest_api / csv / excel 五个连接器 selftest 全绿（含 mysql/pg 增量与
  mysql 错误密码 → E_AUTH_FAILED）
- M0-08 同步引擎与 worker：`app/worker/{engine,sink,cron,main}.py`、`app/core/crypto.py`（HKDF + AES-256-GCM
  凭据加解密）、`app/models/sync.py`（data_source/data_connection/sync_job/sync_run/sync_cursor ORM）；
  支持 full/incremental/cdc、ODS 建表与结构漂移校验、`_batch_id/_source_table/_ingested_at`、
  ReplacingMergeTree 幂等、先写后推游标、可重试错误退避重试（2/8/30s）、写入整批重试一次、
  单任务 advisory lock 串行、partial 判定与续传、worker `--once` 与 cron 轮询
- 验收通过：full 重复执行 CH FINAL 计数幂等；incremental 游标推进（0 新行/新增 1 行）；故障注入断网后
  `sync_run.status=partial`、已写批次与游标保留，恢复后从游标续传成功；worker CLI `--once` 通过
- `deploy/docker/docker-compose.dev.yml`：vm43 开发用最小栈（PG 16 + ClickHouse 24.8，带内存上限）
- M0-09 ClickHouse 四层建库：`deploy/shared/ch_init.sql`（ODS 示例表含 `_batch_id/_source_table/_ingested_at`、
  `ReplacingMergeTree(updated_at)`、按月分区与 12 个月 TTL）；CHK-05（CH 可写）、CHK-06（MinIO 桶）、
  CHK-08（磁盘 <85%）、CHK-09（DATA_DIR 属主）落地
- M0-10 示范源：`scripts/seed_demo_source.py` 生成 `datahub_demo` 18 张表 240,417 行（生产/质量/设备/仓储/采购/
  主数据），90 天连续无断档，注入负数量与分母为 0 各 1 条，含中文与 `（）/·φ` 特殊字符，`--reset` 幂等
- M0-11 dbt 项目：`dbt/`（dbt_project.yml + 10 个模型 + 26 个 data test + `generate_schema_name` 宏），
  `scripts/sync_demo_ods.py` 把 18 张表同步进 ODS（240,417 行全 success）；
  `dbt build` **36/36 PASS**，产出 `target/manifest.json`
- M0-12 调度骨架：`backend/app/scheduler/definitions.py`（Dagster assets `ods_sync` → `dbt_build`，
  `daily_pipeline` job + 每日 02:30 调度），手动 materialize 全链路成功（ODS 18 job 16.5s + dbt 10.8s）
- M0-13 三形态部署脚本 + 16 项自检：
  - `deploy/shared/{.env.example,post-deploy-check.sh}`；`deploy/baota/{rewrite.conf,datahub-scheduler.service,datahub-worker.service,keepalive.sh}`；
    `deploy/docker/{Dockerfile,nginx.Dockerfile,nginx.conf,docker-compose.yml,docker-compose.airbyte.yml}`；
    `deploy/native/{install.sh,uninstall.sh,datahub-api.service,datahub-scheduler.service,datahub-worker.service,nginx.conf}`；`docs/DEPLOYMENT.md`
  - 后端补齐 CHK-07/10/11/12/13/14：`app/api/v1/metrics.py`（`output_qty` 最小查询冒烟）、
    `app/api/v1/ws.py`（`/api/ws` 登录态升级、订阅协议、30s 心跳/90s 超时）、`app/core/heartbeat.py`（app_setting 心跳落库）、
    worker 每轮写心跳与队列数、Dagster `scheduler_heartbeat` sensor 每 30s 写心跳；`app/api/v1/health.py` 16 项全落地（含 CHK-15/16 版本与时区一致性）
  - `scripts/ws_probe.py` 独立 WebSocket 探针；宝塔形态 `post-deploy-check.sh --form baota` **16/16 PASS**；
    Docker 形态 `docker compose config` 校验通过（运行验证在 vm43 执行）
- M0-14 前端骨架（Vue 3 + TS + Vite 5 + Pinia + vue-router）：
  - `frontend/src`：`main.ts`、`App.vue`、`router`（权限守卫 + 403/404）、`layouts/MainLayout.vue`
    （左侧菜单按权限码过滤、顶栏角色与退出、版本取自 `/health`）、`stores/{user,notify}`、
    `directives/permission.ts`（`v-permission` 无权限不渲染）、`api/`（http 封装统一 trace_id/toast、auth/health/sources/extensions/metrics/users）
  - `plugin.ts` 扩展宿主前端契约：`registerRoute/registerMenu/registerComponent`、按
    `/api/v1/extensions?status=enabled` 逐个动态 import `/.app-assets/<key>/plugin.js?v=<version>`，单扩展失败只降级该菜单
  - 页面：登录、首页概览（16 项自检明细 + output_qty 近 7 日 + 数据源计数）、数据源列表/详情（连接、任务、运行历史）、
    扩展管理（安装/启停/卸载）、用户与角色、403/404
  - 构建链：`npm run build`（含 `dist/VERSION`）、`npm run build:plugins`（生成 `dist/.app-assets/core/plugin.js` 并可收编 `frontend/plugins/<key>/plugin.js`）、
    `npm run check:assets`（本地校验首行版本注释，`--url=http://host` 线上断言 200 且非 SPA 兜底 HTML）
  - 后端补只读接口 `app/api/v1/sources.py`（`/sources/connectors`、`/sources`、`/sources/{key}`、`/sync-jobs`、`/sync-jobs/{key}/runs`）
  - 验收：`npm run build` 与 `vue-tsc --noEmit` 通过；`check:assets` 本地与线上均 PASS；
    宝塔形态 `post-deploy-check.sh` 16/16 仍全绿；浏览器实测登录、首页 16/16、数据源列表 `datahub_demo`、导航含扩展管理与用户与角色
- M1-01 / M1-02 dbt 层验收：新增 `scripts/verify_m1_dbt.py`
  - M1-01：5 张 DWD 表行数 == ODS `FINAL` 去重后行数，主键唯一（`uniqExact`）
  - M1-02：`dws_production_output_daily` / `dws_quality_daily` / `dws_equipment_oee_daily` 抽样最近 3 天、
    `dws_delivery_ontime_monthly` 全月，与 MariaDB 源库手算 SQL 逐项一致（含 OEE 三项分项与总 OEE 重算）
  - 运行结果：`RESULT: PASS failures=0`
- M1-03 / M1-04 指标 DSL 与编译器（闭源扩展仓 `cenkor-datahub-enterprise/metric-engine`）：
  - `backend/semantic.py`：DSL v1 解析 + `validate_spec` 规则校验，覆盖 8 类失败码
    `DSL_INVALID / SOURCE_MISMATCH / DIMENSION_UNKNOWN / RATIO_INVALID / BASE_METRIC_UNPUBLISHED /
    AGG_NOT_ALLOWED / HINT_REJECTED / SQL_COMPILE_FAILED / HASH_COLLISION`；支持派生指标继承 base_metric
  - `backend/compiler.py`：`QueryRequest → QueryIR → compile_sql` 纯函数；聚合/比率/时间粒度/过滤/行级权限下推/
    排序/LIMIT/SETTINGS；`compile_fingerprint` SHA-256 稳定；`ScopeDimensionMissing` 对应 403 `SCOPE_DIMENSION_MISSING`
  - `backend/tests/test_semantic_compiler.py`：17 个 unittest 全通过；编译 SQL 在 ClickHouse 实测
    `EXPLAIN SYNTAX` 通过并返回数据（`output_qty` / `order_fulfill_rate`）
- M1-05 / M1-06 指标 CRUD / 试算 / 发布版本 / 查询缓存：
  - metric-engine 新增迁移 `20261222_1300_metric_engine`（挂载在核心 head `20261221_1100_rbac_full` 之后，
    建 `metric/metric_version/dimension/metric_dimension/dataset/dataset_version_pin`）；
    `metric_engine_models.py`、`metric_engine_cache.py`（进程内 TTL+LRU，`CACHE_TTL_SECONDS/CACHE_MAX_ENTRIES`）、
    `metric_engine_service.py`、`router.py`、`hooks.py`、`seeds/output_qty.yaml`
  - 接口：`GET/POST /api/v1/metrics`、`GET/PUT /api/v1/metrics/{key}`、`POST .../preview`（≤100 行不落库）、
    `POST .../publish`（校验 → 编译 → EXPLAIN → 写 `compiled_sql/compiled_hash`，旧版自动 `deprecated`）、
    `GET .../versions`、`GET .../versions/{no}`、`POST .../query`（支持 `version` 钉旧版）、`GET /api/v1/dimensions`；
    扩展自身路由 `/api/extensions/metric-engine/*` 同样可用
  - 核心 `api/v1/metrics.py` 改为纯网关委托（未启用扩展返回 403 `EXTENSION_DISABLED`）；loader 调整启用顺序为
    「钩子 → 迁移 → on_startup」；CHK-03 合并核心与扩展 versions 目录判定单 head（2026-12-23 迁移链拆分后改为逐链判定，见 Changed）
  - 验收 `scripts/smoke_metrics.py` **23/23 PASS**：草稿→试算→发布 v1→查询缓存命中→改草稿 v2→
    发布前仍读 v1→发布后旧版 deprecated 且缓存失效→指定旧版查询→派生指标→8 类错误码（AGG_NOT_ALLOWED /
    BASE_METRIC_UNPUBLISHED 等）→扩展路由；宝塔 16 项自检 **16/16 PASS**（CHK-04 loaded=1，CHK-07 rows=7）
- M1-07 制造业指标包（闭源扩展仓 `cenkor-datahub-enterprise/manufacturing-metrics`）：
  - 扩展 `manifest_version: 2`，依赖 `metric-engine>=1.0.0`，`on_startup` 钩子调用
    `manufacturing_metrics_service.import_pack`：按文件名顺序解析 `metrics/*.yaml`，已存在 key 跳过，
    新指标 `create_metric` + `publish_metric` 自动发布；单条失败只记录不中断
  - `metrics/` 20 个指标 YAML：生产 8（`output_qty/plan_qty/order_count/completion_rate/defect_qty/
    production_defect_rate/peak_line_output/active_line_count`）、质量 7（`inspect_count/fail_count/sample_qty/
    inspection_defect_qty/inspection_defect_rate/defect_record_qty/invalid_sample_count`）、设备 5
    （`oee/availability/performance/run_minutes/downtime_minutes`），全部基于现有 4 张 DWS 表可编译
  - 维度共享化：`date/month/workshop/line/machine` 改为跨表共享维度（`source_table=""`，列
    `stat_date/stat_month/workshop_id/line_id/machine_id`）；`bootstrap()` 改为维度 upsert，并在
    `output_qty` 已存在时按新维度重编译刷新 `compiled_sql/compiled_hash`；metric-engine manifest 升级 v2
  - 验收：启用后 `/api/v1/metrics` 共 20 个；停用再启用仍为 20（幂等）；三张 DWS 指标抽样查询均返回数据
- M1-08 数据集与口径钉版：
  - metric-engine 服务层新增 `list_datasets/create_dataset/get_dataset/update_dataset_pins/query_dataset`，
    扩展 `router.py` 增 `/datasets*` 端点；核心新增 `api/v1/datasets.py`（权限码 `datahub:dataset:read/write`）
    并在 `main.py` 注册 `/api/v1/datasets*` 网关
  - 创建校验 key 正则、metric_keys 非空且存在、dimension_keys 已登记、refresh_mode；重复 key 返回 409
  - `PUT /datasets/{key}/pins` 全量替换钉版，校验指标属于数据集、版本存在且非 draft、`pinned_reason` 必填；
    响应返回 `affected{dashboards,datasets,metrics[{metric,from_version,to_version}]}`，审计 `dataset.pins_update`
  - `POST /datasets/{key}/query` 支持 `metrics` 子集，有钉版按 `pinned_version` 查询、否则跟随当前发布版，
    响应逐项返回 `metric/metric_version/columns/rows/row_count/cached/elapsed_ms`
  - 验收 `scripts/smoke_datasets.py` **23/23 PASS**：20 指标、幂等导入、联合查询、钉版 v1 后发布 v2
    数据集仍返回 `metric_version=1`、详情显示 current=2/pinned=1/effective=1、解除钉版影响范围、
    可钉 deprecated 版本、不存在版本/缺 reason/非数据集指标均 422、扩展路由可用；
    宝塔 16 项自检 **16/16 PASS**（CHK-04 loaded=2、CHK-11 keys=manufacturing-metrics,metric-engine）
- M1-09 ADS 物化路径与刷新 job：
  - metric-engine 新增 `refresh_dataset/refresh_all_materialized_datasets` 与 ADS 读路径
    `_query_ads_metric`：按 `dataset.metric_keys` 与钉版/当前版本重编译，写入
    `datahub_ads.{ads_table 或 ads_<dataset>}_{metric}`（`ReplacingMergeTree(_refreshed_at)`，
    含 `stat_date`、维度列、`value`、`metric_version`、`_refreshed_at`），刷新时重建/清空表并写入，
    清对应指标缓存；响应含 `ads_table/rows_written/time_range/sql`
  - 物化数据集查询优先读 ADS（完整维度粒度直接读；可加聚合 sum/count/avg/max/min 维度上卷在 ADS 上聚合；
    比率/去重计数下卷或过滤/非日粒度回退即席），响应逐项带 `source=ads|inline` 与 `metric_version`
  - 新增 `POST /api/v1/datasets/{key}/refresh`（核心网关 + 扩展路由，权限 `datahub:dataset:write`，审计 `dataset.refresh`）；
    Dagster 新增 `ads_refresh` asset（`dbt_build` 下游，纳入 `daily_pipeline` 与 `--materialize`），
    通过 `execute_ads_refresh_all` 调用扩展刷新全部 active 物化数据集
  - 验收 `scripts/smoke_ads_lineage.py`：物化刷新写入 3 张 ADS 表 2088 行；ADS 与即席查询在完整维度粒度、
    维度上卷、时间范围+双维度三类对照均逐行一致；inline 数据集仍走即席；Dagster `ads_refresh` materialize 成功
- M1-10 血缘基础写入（语义层编译产生边）：
  - 新建闭源扩展 `governance`（manifest v2，依赖 `metric-engine>=1.0.0`，迁移
    `20261222_1400_governance` 建 `lineage_node/lineage_edge/quality_rule/quality_run/asset_catalog`）；
    `governance_models.py`、`lineage_service.py`、`hooks.py`、`router.py`、`frontend/plugin.js`
  - 语义层解析：指标发布时（metric-engine `publish_metric` 后可选调用 `lineage_service.sync_metric_lineage_by_key`）
    与 governance 启用/重建时写入 DWS 表级 + 字段级 `compile` 边（比率指标记录分子/分母列）、派生指标 `derive` 边、
    数据集 `bind` 边与物化 ADS `materialize` 边；`POST /api/v1/lineage/rebuild` 仅重建非 manual 节点/边并写审计
    `lineage.rebuild`，连续两次重建节点/边数一致
  - 核心新增 `api/v1/lineage.py` 网关（`GET /api/v1/lineage/{asset_type}/{asset_key}?direction=up|down&depth=&column=`、
    `POST /api/v1/lineage/rebuild`，权限 `datahub:catalog:read/admin`），并在 `main.py` 注册
  - 扩展宿主修复：`_upgrade_extension_migrations` 动态合并所有扩展 + 核心的 `versions` 目录到
    `version_locations`，解决多扩展迁移链（metric-engine → governance）互相不可见导致的 revision 解析失败
  - 验收：`GET /api/v1/lineage/metric/oee?direction=up&depth=3` 返回 metric `oee` 上游
    `datahub_dws.dws_equipment_oee_daily`（`compile` 边 `avg(oee)`），`column=true` 含字段级节点；
    重建幂等（43 节点/51 边，含 metric/dws/dataset/ads）；发布 completion_rate 新版本后血缘自动刷新；
    宝塔 16 项自检 **16/16 PASS**（CHK-03 head=20261222_1400_governance、CHK-04 loaded=3、
    CHK-11 含 governance plugin.js）
- M2-01 dbt manifest 血缘解析：
  - governance `lineage_service.py` 新增 `sync_dbt_lineage`：读取 `dbt/target/manifest.json`，
    model 表级边按 `depends_on`（source→ods、model→dwd/dws/ads，含 GROUP BY 标 aggregate），
    字段级边用 sqlglot（去除 `FINAL`、结合 ClickHouse `system.columns` schema）解析 SELECT 投影到源列；
    来源优先级 semantic > dbt > dagster，不覆盖 manual 节点
  - 解析失败自动降级为表级；`POST /api/v1/lineage/rebuild` 重建三源（语义层 + dbt + Dagster），
    连续两次重建结果一致（当前 256 节点 / 234 边）
- M2-02 Dagster asset 解析：
  - governance 新增 `sync_dagster_lineage`：从 `sync_job` 生成 `sync:{job_key}`（source）→ `datahub_ods.<target_table>`
    （transform `sync`）边，从物化 dataset 生成 `ads:{dataset_key}` → `datahub_ads.<ads_table>`（`materialize`）边；
    governance `on_startup` 改为 `sync_all_lineage` 三源回填
  - 验收：`ods/datahub_ods.ods_datahub_demo_work_order` 向上可追到 `sync:demo_work_order`
- M2-03 影响分析：
  - `trace` 上下游 BFS 的 `impacted_metrics/impacted_datasets/impacted_dashboards` 改为按访问子图节点统计；
    `GET /api/v1/lineage/ods/datahub_ods.ods_datahub_demo_work_order?direction=down&depth=8`
    返回 15 个受影响指标与 2 个数据集
- M2-04 质量规则引擎：
  - governance 新增 `quality_service.py`：支持 `not_null/unique/enum/range/regex/sql/volatility` 7 类规则；
    SQL 规则限制单条 SELECT、禁止手写库名与危险关键字；`volatility` 复用指标服务近 7 日值判定；
    失败写入 `sample_json`（≤20 行）并分发告警（读 `app_setting.alert.channels` 的 Webhook，
    无通道时记录 `quality.alert` 审计与日志）；`quality.run`/`quality.alert` 审计
  - 核心新增 `api/v1/quality.py` 网关 + 扩展 `/quality/*` 路由：规则列表/新建/更新/立即执行/结果历史；
    Dagster 新增 `quality_check` asset（`dbt_build` 下游，error 级失败阻断 `ads_refresh`），
    `ads_refresh` 依赖改为 `[dbt_build, quality_check]`
- M2-05 10 条预置规则：
  - `seed_rules` 幂等写入 10 条规则（工单号非空/唯一、完工数量非负、状态枚举、完工≤计划 110%、
    OEE 值域 0~1、抽样数量非负、检验不良数非负、产量日波动≤30%、ODS 近 2 小时入湖）；
    governance 启用时自动播种
  - 验收 `scripts/smoke_quality.py` **18/18 PASS**：10 条预置规则、6 条 error 规则干净数据全通过、
    临时越界规则 fail + 20 行样本 + 告警分发记录、结果历史、非法类型 422、扩展路由；
    Dagster `quality_check` materialize 成功；宝塔 16 项自检 **16/16 PASS**
- M2-06 资产目录与搜索：
  - governance 新增 `catalog_service.py`：`sync_asset_catalog` 自动同步指标/数据集/血缘节点到
    `asset_catalog`（保留人工描述/标签/域，重建与启用时触发）；`search_assets` 使用 PG
    `to_tsvector/plainto_tsquery`（命中 <5 回退 ILIKE），支持 `q/type/domain/owner/tag/分页`，
    并支持 `app_setting.catalog.aliases` 与内置中文别名；详情聚合表字段（ClickHouse `system.columns`）、
    关联指标、质量结果、上下游血缘；`PUT` 可改描述/标签/域并写 `catalog.update` 审计
  - 核心新增 `api/v1/catalog.py` 网关 + 扩展 `/catalog/*` 路由
- M2-07 行级权限：
  - governance 新迁移 `20261222_1500_governance_auth` 建 `user_dimension_scope` / `column_mask_rule`；
    新增 `authz_service.py`（`GET/PUT /api/v1/permissions/scopes`，审计 `perm.scope_update`）
  - metric-engine `query_metric` 接入 `_resolve_scope`：超管 bypass、用户直配优先、否则角色默认
    `app_setting.role_scope:{role}` 并集；严格模式（未配置任何范围）编译 `1=0` 返回空结果；
    缓存键纳入 scope hash；响应回显 `scope_applied`；缺受限维度返回 403 `SCOPE_DIMENSION_MISSING`；
    `/auth/me` 返回 `scopes`；物化数据集 ADS 直读仅限超管，普通用户走即席以应用 RLS/脱敏
- M2-08 列级脱敏：
  - 支持 `phone/id_card/amount/email/regex/full` 6 种脱敏；`metric-engine` 按
    `column_mask_rule`（target_scope=metric/table，支持维度 source_column 映射）对结果行脱敏，
    响应返回 `masks_applied`；命中脱敏规则的查询跳过缓存读写（免脱敏角色同样不写缓存）
  - 新增 `GET/POST/DELETE /api/v1/permissions/masks`（审计 `perm.mask_update`）
- M2-09 审计覆盖：
  - 审计写入增加 `trace_id` 上下文变量（中间件写入），扩展服务层审计自动携带 trace_id；
    `dataset.pin_change`、`quality.rule_write` 对齐 07 篇动作名；新增 `GET /api/v1/audit-logs`
    （admin 权限，按 action/target/actor/时间过滤分页，查询自身写 `audit.query`）
- M2-10 CI 门禁：
  - 新增 `scripts/guard.sh`（G1~G7：开源迁移闭源表名、闭源目录、指标 YAML、核心引用闭源包、
    前端闭源页面、迁移图断链、requirements 闭源依赖）与 `.github/workflows/guard.yml`；
    本地验证默认 GUARD PASS，故意放入 `metrics/oee.yaml` 时 G3 失败（GUARD FAIL）
  - 验收 `scripts/smoke_m2_authz_catalog.py` **23/23 PASS**：中文搜索命中 oee、标签搜索、资产详情/更新、
    行级范围仅返回 workshop=1 且 `scope_applied` 回显、缺维度 403、脱敏值+`masks_applied`、
    免脱敏角色明文且不写缓存、phone/id_card/email 脱敏格式、审计覆盖与 trace_id；
    宝塔 16 项自检 **16/16 PASS**（head=20261222_1500_governance_auth、loaded=3）
- M3-01 ~ M3-08 看板工作室与预警（闭源扩展 `cenkor-datahub-enterprise/dashboard-studio@1.0.1`）：
  - 新增扩展迁移 `20261222_1600_dashboard_studio`（`dashboard/dashboard_version/alert_rule`）；
    `dashboard_service.py`：layout_json v1 校验（12 栅格边界、组件 id 唯一、禁止 sql/connection 键）、
    看板 CRUD、PUT 自动生成版本并回到 draft、发布校验（指标已发布且版本非 draft，失败 422 返回 errors）、
    版本历史、render（`$filters.*` 解析、字符串时间范围转 dict、组件钉版 metric_version、单组件失败隔离、
    refresh_cache 清指标缓存）、3 套行业模板（production_overview / quality_overview / equipment_screen，
    导入自动钉当前发布版指标）、看板血缘同步
  - `alert_service.py`：预警规则 CRUD（通道校验读 `app_setting.alert.channels`）、评估（按指标当前值比较
    gt/gte/lt/lte/eq/ne，静默期查最近 `alert.fired` 审计，静默期内不重复推送）、Webhook 推送（msgtype=text 文本）、
    写 `alert.rule_write` / `alert.fired` 审计；列表回显 `last_fired_at` / `silenced`
  - 核心新增网关 `api/v1/dashboards.py`、`api/v1/alerts.py`（权限 `datahub:dashboard:read/write/publish`，
    `execute_alert_eval` 供 Dagster），并在 `main.py` 注册；Dagster 新增 `alert_eval` asset（依赖 `dbt_build`，
    加入 `daily_pipeline` 与 `--materialize`）
  - governance `lineage_service` 新增 dashboard 源解析（metric/dataset → dashboard 的 render 边，
    savepoint 容错表不存在），`rebuild` 产出 dashboard 节点与影响分析 `impacted_dashboards`
  - 前端：宿主 `main.ts` 暴露 `window.Vue`；`dashboard-studio/frontend/plugin.js` 注册菜单「看板工作室」「预警规则」
    与路由 `/ext/dashboard-studio/studio`、`/studio/:key/edit`（12 栅格画布、8 类组件添加、拖拽定位、
    属性面板含指标/维度/钉版版本/位置尺寸、保存/发布/预览/撤销/重做）、`/studio/:key/view`（筛选联动、
    SVG 图表与表格渲染、组件口径版本回显）、`/screen/:key`（1920×1080 等比缩放大屏、60s 刷新）、
    `/ext/dashboard-studio/alert`（规则新建/评估/列表）
  - `frontend/scripts/check-assets.mjs` 插件首行校验改为合法 semver 格式（与宿主 VERSION 解耦）
  - 验收 `scripts/smoke_m3.py` **25/25 PASS**：3 模板、模板导入钉版、布局无损、5 组件渲染有数据、
    c4 钉旧版 v1 渲染仍走 v1、保存 v2/版本列表、发布与查看一致、坏指标发布 422、栅格越界 422、
    大屏模板 6 组件渲染、metric→dashboard 血缘与 rebuild 含 dashboard、预警创建/触发/Webhook 收到/审计
    alert.fired/静默不重推/改阈值不触发/未配置通道 422/只读用户创建看板 403；
    浏览器实测菜单、模板卡片、设计器、查看器（卡片/折线/表格）、大屏（6 组件）与预警页；
    `check:assets --url http://localhost` PASS；宝塔 16 项自检 **16/16 PASS**
    （head=20261222_1600_dashboard_studio、loaded=4、CHK-11 keys 含 dashboard-studio）；`guard.sh` GUARD PASS
- M4-01 ~ M4-06 交付收口：
  - `docs/DEPLOYMENT.md` 定稿：三形态完整安装序列（中间件 → 建库 → 代码/venv → `.env` → 迁移 → API 托管 →
    调度/worker → 前端构建 → 站点反代 → 16 项自检 → 启用扩展）、`.env` 全量 key 分组、
    **扩展迁移不得用 CLI 手动执行**（宿主启用扩展时合并所有扩版本目录后升级）、16 项判读表、交付包说明
  - 新增 `deploy/baota/README.md`：宝塔面板逐项配置表（Python 项目/站点/伪静态四段/调度托管）、
    首次安装照抄序列、禁用 `kill/nohup/setsid` 等 10 条实测坑、日常运维命令
  - 新增 `docs/UPGRADE-ROLLBACK.md`：升级决策矩阵（改动类型 → 重启/迁移/命令）、发布前检查单（含基线自检与
    `pg_dump`）、三形态标准升级步骤、代码/迁移/扩展/数据四类回滚、`APP_SECRET_KEY` 轮换注意、
    指标与看板口径变更流程、演练记录
  - 新增 `docs/FAQ.md`：37 条真实故障（反代四段、插件缓存与 `SyntaxError`、`.env` 属主、EACCES、
    扩展 `failed` 不自动重试、`Can't locate revision`、`SCOPE_DIMENSION_MISSING`、未钉版导致口径追溯、
    ADS 聚合差异、缓存不失效、看板发布 422、预警不推送、调度未重启、质量规则阻断 ADS、
    `CHK-03/08/13/14/15/16` 处置、WSL 本地验证与宿主机内存不足、Docker 镜像源/DNS/构建/反代等）
  - 新增 `scripts/rehearse_upgrade_rollback.sh`：可逆演练（基线自检 → 插件产物热升级 → 回滚 →
    `VERSION` 升级 → 回滚 → 功能抽检），每步断言 16/16，退出时自动恢复基线
  - 新增 `scripts/delivery_check.sh`：交付物静态校验 47 项（版本与文档、`.env` 关键 key、Shell 语法、
    三形态产物完整性、`docker compose config`、systemd unit 语法、前端构建产物与插件资源、冒烟脚本）
  - 新增 `scripts/make_release.sh`：源码包 + 宝塔/ Docker/ 原生三份部署包 + `RELEASE.md` + `SHA256SUMS`
  - M4-06 前端新增「关于」页（`/about`，无权限要求）：展示 `dist/VERSION` / API 版本 / package 版本三方一致性
    （CHK-15 可视化）、构建时间、运行环境、扩展清单与交付文档入口；`write-version.mjs` 同步产出
    `dist/build-info.json`
  - 验收：`delivery_check.sh` **47/47 PASS**；`make_release.sh` 产出 4 个包 + `SHA256SUMS` 且
    `sha256sum -c` 全部 OK；`rehearse_upgrade_rollback.sh` **RESULT: PASS**（插件热升级与回滚、
    `VERSION` 0.1.0→0.1.1→0.1.0 各步 16/16，回滚后 4 扩展 loaded、指标查询与看板列表正常）；
    宝塔 16 项自检 **16/16 PASS**；浏览器实测「关于」页显示「CHK-15 版本一致」与 4 个扩展；
    `guard.sh` GUARD PASS
- 补齐 M0-02 遗留项：闭源仓新增 `pack.py`（P1~P10 闸门：manifest/plugin 首行/迁移单 head/
  迁移目录外建表拦截/dependencies 可解析/禁入文件/包体 ≤8MB/lint 警告/版本不降级/产出 zip+sha256）；
  `--all` 在无扩展时给出明确提示且退出码 0；4 个扩展全部 **PASS**，产物落 `cenkor-datahub-enterprise/dist/`
- M3 出口 FE-1 ~ FE-7 前端验收闭环（详见 `docs/FE-ACCEPTANCE.md`）：
  - 修复**只读用户加载不到插件**：插件加载原依赖管理员接口 `GET /extensions?status=enabled`，普通用户 403
    导致扩展菜单与路由整体缺失；新增 `GET /api/v1/extensions/enabled`（任意登录用户可读，仅返回
    key/name/version/status），前端改为调用该接口
  - 修复**刷新/直达插件路由 404**：`/screen/:key`、`/ext/...` 初始匹配到 `not-found` 时，路由守卫先加载
    插件路由再重新解析当前地址；`loadPlugins` 增加单例 Promise 去重
  - 新增 `scripts/verify_fe.py`（FE-1~FE-4 自动化）与 `docs/FE-ACCEPTANCE.md`（FE-1~FE-7 逐条证据）
  - 验收：`verify_fe.py` **11/11 PASS**（403 三种写操作、维度来自指标定义、布局无损、日期筛选联动、
    钉版 v1/v5 渲染与按版本查询逐行一致）；浏览器实测 viewer 打开设计器跳 `/403` 且无工具栏、
    1366×768 大屏 `scale=0.7111` 且 `scrollWidth/Height` 等于视口、禁用 dashboard-studio 后两菜单消失且
    启用后恢复；`check:assets` 对 HTML 兜底资源报「Nginx 缺少 ^~ /.app-assets/ 配置」；
    `smoke_m3.py` ALL PASS、宝塔自检 **16/16 PASS**、`guard.sh` GUARD PASS
- Docker 形态支持与宝塔/原生同机共存（端口与数据目录全部可覆盖）：
  - `deploy/docker/docker-compose.yml` 宿主机端口参数化：`HTTP_PORT` / `API_PORT` / `DAGSTER_HOST_PORT` /
    `CH_HTTP_PORT` / `CH_TCP_PORT` / `MINIO_PORT` / `MINIO_CONSOLE_PORT`，容器内端口不变；
    `DOCKER_DATA_DIR` 可指到宿主本地盘（避免 PG 落在 `/mnt/c` 9p 挂载），`COMPOSE_PROJECT_NAME` 可多实例
  - 新增 `deploy/docker/.env.docker`（同机共存示例：18080/18610/18123/19110/19020 + `/opt/datahub-docker/data`）；
    `env_file` 改为可选（`required: false`），无 `backend/.env` 也能独立启动；api 保留
    `host.docker.internal:host-gateway`，`PUBLIC_BASE_URL` 默认走容器网络前端服务名（见下文反代校验说明）
  - 修复 minio 镜像来源：Docker Hub 的 `minio/minio` 已全线下架（`latest` 与历史 `RELEASE.*` 均不存在），
    quay 官方源在受限网络返回 401；compose 默认改用同源重建镜像 `pgsty/minio:latest`（命令/端口兼容），
    保留 `MINIO_IMAGE` 覆盖
  - 新增 `deploy/docker/preload-images.sh`：经镜像站预拉基础镜像并打回官方标签，兼容 DNS 污染/镜像站限速场景，
    同时给出离线 `docker save` / `docker load` 清单
  - `docs/DEPLOYMENT.md` 第 3 节补充端口变量表、同机共存示例与数据目录约束；`docs/FAQ.md` 增补 3 条
    Docker 故障（minio 标签、registry 不可达、端口冲突 + 9p 数据目录）
  - 修复前端镜像构建（`deploy/docker/nginx.Dockerfile`）：构建阶段缺 `/app/VERSION` 时 `write-version.mjs`
    直接退出 1，缺 `backend/extensions/*/frontend/plugin.js` 时 `build:plugins` 只产出 `core`（启用扩展后
    CHK-11 报 `plugin.js 404`）；已补 `COPY VERSION` 与 `COPY backend/extensions`
  - 反代校验改走容器网络：`PUBLIC_BASE_URL` 默认 `http://frontend`（WSL2 下容器访问宿主已发布端口
    实测超时，`host.docker.internal` 保留为可选）；新增 `EXTENSIONS_HOST_DIR`，企业版扩展目录直接挂进
    api/scheduler/worker（默认挂仓库内置 `backend/extensions`）
  - Docker 形态**实测 16/16 PASS**（与宝塔形态同机共存：18080/18610/18123/19110/19020/19021）：
    迁移 + admin 初始化 + MinIO 建桶 + 4 个扩展启用 + 演示数据链路（造数 240,417 行 → ODS 18 job → dbt 10 模型）
    全通；`output_qty` 基线指标幂等导入（rows=7）、插件 4 个 key 全 200、WebSocket 101
  - `docs/DEPLOYMENT.md` / `docs/FAQ.md` 同步 Docker 实例化步骤与 3 条新故障（CHK-11 构建缺 VERSION/插件、
    `host.docker.internal` 超时、CHK-07 缺 DWS 表导致指标种子跳过）

### Changed
- **迁移链拆分（2026-12-23）**：闭源扩展不再串在开源核心链后面。核心 `alembic_version` 与每个扩展
  `alembic_version_<key>`（`-`→`_`）各自独立成表，每条链各自单 head；扩展首条迁移只锚定核心 head，
  扩展间先后关系只由 `manifest.json` 的 `dependencies` 表达，迁移链不再跨扩展引用。落地项：
  `loader._migration_version_locations` 只挂「本扩展 + 核心」；三份扩展 `env.py` 按 `version_table`
  写入各自版本表；`scripts/check-migration-graph.py` 改为逐链校验（新增 `--core`、`--list`，
  并断言扩展 `down_revision` 不引用其他扩展）；`health/deep` 的 CHK-03 改为「核心 1 头 + 每扩展各 1 头」；
  新增 `scripts/stamp_migration_split.py`（幂等，历史库一次性拆表，只动 `alembic_version*` 四张表）；
  `docs/FAQ.md`、`docs/DEPLOYMENT.md`、`docs/DEPLOY-GUIDE.md` 与 `datahub-design` 01/02/06/10/11 篇
  口径同步为「核心 1 头 + 每个扩展各 1 头」

### Notes
- 端口按现场实测避让：API 8610、ClickHouse HTTP 8123 / native 9110、MinIO 9020/9021
