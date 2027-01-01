# Cenkor DataHub 接入规范

> 版本：v1.3
> 适用：Cenkor DataHub v0.4.x（VM43 生产实例，`/www/wwwroot/datahub`）
> 状态：正式执行。今后接入任何业务系统（CRM / ERP / MES / QMS / WMS / 第三方 SaaS 等）一律按本规范走，不再逐次重新设计。
> 维护：本文件为唯一权威版本，不再保留 `sync_*` 副本。

---

## 1. 适用范围与术语

| 术语 | 含义 |
| --- | --- |
| 业务系统 | 产生业务数据的系统，如 CRM、ERP、MES、QMS、WMS |
| Hub | Cenkor DataHub 数据中台本体 |
| 通道 | Hub 取数/送数的方式，共四类：库直连、消息流、REST API、文件 |
| 连接器 | Hub 侧实现某个通道的驱动，见 `backend/app/connector/builtin/` |
| 主数据 | 跨系统共享、需唯一权威的实体：客户、供应商、物料、BOM、员工、组织、仓库、会计科目 |
| 业务数据 | 只属于某个系统内部的单据与流水：订单、工单、检验单、出入库单 |
| SoR | System of Record，某类数据的记录权威方 |
| 数据服务 | Hub 把数据集发布成 REST 接口供外部消费（`/api/v1/data-service`） |
| 主数据服务 | Hub 把主数据发布成 REST 接口供外部消费（`/api/v1/master-data/api/{service_path}`） |
| 事件订阅 | Hub 主动把事件推送到外部 `target_url`（出站） |

---

## 2. 三条铁律

**铁律一：谁的数据归谁，Hub 只做统一与分发。**
Hub 不抢业务系统的记录权。MES 的工单、CRM 的商机永远在各自系统里，Hub 只做副本、口径统一和跨系统分发。Hub 绝不直接写业务库的业务表。

**铁律二：数据往上走，系统零改动；往下走，系统开个门。**
- 业务系统 → Hub：系统侧只需要一个只读账号 / 一个 API Key / 一个 topic 权限，**不改一行代码**。
- Hub → 业务系统：系统侧必须提供一个接收入口（POST 端点 + 幂等 + 签名），这是唯一需要两边同时开发的场景。

**铁律三：能连库就连库，能不实时就不实时。**
库直连最稳（增量好做、不受对方接口改版影响）。实时链路成本是批处理的 5 倍以上，除非业务等不起（如产线过站），一律先批处理，T+1 或 15 分钟级。

---

## 3. 接入方式选型

### 3.1 决策顺序（自上而下，命中即停）

1. **数据库可达且能建只读账号** → 库直连（首选）
2. **有 Kafka 且业务需要秒级** → 消息流
3. **只有 HTTP API** → REST API 连接器
4. **只有导出文件 / 对象存储** → 文件通道（兜底）
5. 以上都不成立 → 该系统的负责人先解决可达性，接入暂缓

### 3.2 通道对比

| 通道 | 连接器 | 延迟 | 系统侧改动 | Hub 侧工作量 | 适用 |
| --- | --- | --- | --- | --- | --- |
| 库直连 | `mysql` `postgres` `oracle` `sql_server` `dm` `kingbase` `gaussdb` `clickhouse` `mongodb` | 分钟~小时 | 只读账号 | 配置 1 小时 | 95% 场景 |
| 消息流 | `kafka`（增量/CDC，按分区位点续传） | 秒 | topic 读权限 | 配置 4 小时 | 产线、实时看板 |
| REST API | `rest_api`（page/offset/cursor 分页；Bearer/api_key/Basic 鉴权；full/incremental） | 小时 | 一个长期凭据 | 配置 4 小时~1 天 | 第三方 SaaS、云产品 |
| 文件 | `csv` `excel` `s3` `oss` | 天 | 丢文件到目录/桶 | 配置 1 小时 | 老系统、离线数据 |

### 3.3 各系统推荐通道（现状记录）

| 系统 | 部署 | 推荐通道 | 阻塞点 |
| --- | --- | --- | --- |
| ck_crm | bgserver，MySQL 3306 监听全网 | 库直连 | vm43 → 3306 被安全组拦，需加白名单 + 只读账号 |
| ck_crm（备选） | 同上，HTTP 已通（`crm.cenkor.cn` 200） | REST API | 只有 24h JWT，需先加机器凭据（AppKey） |
| ERP（规划中） | 待定，PostgreSQL 16 | 库直连 | 无 |
| MES / QMS / WMS | 待定 | 库直连或 Kafka | 视是否已有 Kafka |
| 第三方 SaaS | 公网 | REST API | 需客户提供 AppKey + 接口文档 |

---

## 4. 通道配置规范

### 4.1 命名

| 对象 | 规则 | 示例 |
| --- | --- | --- |
| 系统代号 | 小写英文，固定映射 | `crm` `erp` `mes` `qms` `wms` `srm` `oa` |
| 数据源 | `<系统代号>-<环境>` | `crm-prod` `mes-test` |
| 数据集 | `<系统代号>_<实体>` | `crm_customer` `mes_work_order` |
| 同步任务 | `<系统代号>:<实体>:<模式>` | `crm:customer:incr` |
| 数据服务 | `<系统代号>-<实体>` | `crm-customer` |
| 主数据服务路径 | `<域>` | `customer` `supplier` `material` |
| API Key 备注 | `<系统代号>-<环境>-<用途>` | `crm-prod-read` |
| 事件类型 | `<域>.<实体>.<动作>` | `mdm.customer.updated` |

### 4.2 库直连要求

**账号（必须只读，命名固定）**

```sql
-- MySQL 示例
CREATE USER 'hub_ro_crm'@'43.132.133.246' IDENTIFIED BY '<强口令>';
GRANT SELECT ON crm.* TO 'hub_ro_crm'@'43.132.133.246';
-- 禁止 GRANT SELECT ON *.*
-- 禁止 GRANT 任何写权限
```

**网络**
- 优先内网 / 专线。
- 走公网必须：源库白名单只开 Hub 出口 IP（`43.132.133.246`），不开放 `0.0.0.0`。
- MySQL 若必须公网，强制 `require_ssl`。

**增量字段（硬性要求）**
每张要同步的表必须具备下列之一，否则只能全量、且必须说明原因：

| 方式 | 字段要求 | 说明 |
| --- | --- | --- |
| 时间戳增量 | `updated_at`（有更新必改） | 首选 |
| 自增/序列增量 | `id` 单调递增 | 仅适用于只追加表 |
| 版本号 | `version` 或 `row_version` | SQL Server 友好 |
| 逻辑删除标记 | `is_deleted` / `deleted_at` | 必须有，否则删不掉 |

**必须同步的元字段**：`id`、`created_at`、`updated_at`、`is_deleted`。
**禁止**：跨库 JOIN 取数、在源库建视图给 Hub 用（源库变更会静默破坏同步）、带业务逻辑的存储过程。

### 4.3 REST API 要求

- 认证：优先 `api_key`（`X-API-Key`），其次 `Bearer`；Basic 仅限内网。
- 凭据有效期：**≥ 1 年或永不过期**，且可独立吊销。24 小时过期的 JWT 不接受。
- 分页：必须明确是 page / offset / cursor 哪一种，page_size 上限写清楚。
- 限流：Hub 侧默认 5 请求/秒、单次超时 10 秒、失败重试 2 次（指数退避）。
- 必须提供：`updated_at` 过滤参数（增量）、总数或 `has_more` 标志（判结束）。

### 4.4 Kafka 要求

- 一个业务实体一个 topic，命名 `<系统>.<实体>.v<主版本>`，如 `mes.work_order.v1`。
- 消息体 JSON，必须带 `event_id`（幂等）、`occurred_at`、`op`（c/u/d）。
- 消费位点由 Hub 管理（`/api/v1/cdc/streams`），重置位点需走变更流程。

### 4.5 文件通道要求

- 文件名带日期：`<系统>_<实体>_<YYYYMMDD>.csv`，UTF-8 无 BOM，首行表头。
- 同一批次只增不改；重跑靠覆盖同名文件。
- 落地目录统一：`s3://<bucket>/landing/<系统>/<实体>/`。

---

## 5. 数据分层与命名

| 层 | 位置 | 命名 | 说明 |
| --- | --- | --- | --- |
| ODS 原始层 | ClickHouse `datahub_ods` | `ods_<系统>_<表>` | 原样落地，不做清洗，保留全字段 |
| DWD 明细层 | ClickHouse | `dwd_<域>_<实体>` | 去重、补维、统一编码 |
| ADS 应用层 | ClickHouse / PostgreSQL | `ads_<主题>_<指标>` | 面向看板与指标 |

**字段规范**
- 命名 `snake_case`，禁止拼音、禁止中文列名。
- 时间统一 `DATETIME`，按 **UTC+8** 存储，字段名后缀 `_at`。
- 金额 `DECIMAL(18,2)`，禁止 float。
- 布尔 `TINYINT(1)` / `BOOLEAN`，命名 `is_*`。
- 枚举统一存码值，中文名走维表，不存中文。
- 每个数据集必须登记：所属系统、SoR、更新频率、责任人、敏感级别。

---

## 6. 主数据规范（最关键的一节）

### 6.1 主数据域与权威源（SoR）

| 域 | 编码前缀 | SoR（谁产生） | 兜底/分发 | 消费方 |
| --- | --- | --- | --- | --- |
| 客户 customer | `CUS` | CRM | Hub | ERP、MES、WMS |
| 供应商 supplier | `SUP` | ERP（采购） | Hub | CRM、WMS |
| 物料 material | `MAT` | ERP | Hub | MES、QMS、WMS、CRM |
| BOM | `BOM` | ERP 或 PLM | Hub | MES |
| 员工 employee | `EMP` | OA / HR | Hub | 全部 |
| 组织 org | `ORG` | OA / HR | Hub | 全部 |
| 仓库 warehouse | `WH` | WMS 或 ERP | Hub | MES、CRM |
| 会计科目 account | `ACC` | ERP | Hub | 全部 |

> 该表就是"谁的数据归谁"的落地。新增主数据域必须先在这里登记，再开发。

### 6.2 三种权威模式

| 模式 | 含义 | 优点 | 缺点 |
| --- | --- | --- | --- |
| A. 业务系统唯一权威 | 某系统说了算，Hub 只存副本 | 简单 | 多系统同时建档必然打架 |
| B. Hub 唯一权威（标准 MDM） | 所有系统建档都先问 Hub 要码 | 最干净 | Hub 挂了全链路停摆 |
| C. 业务系统产生 + Hub 发码（**推荐**） | 系统内部照常建，编码向 Hub 申领，Hub 维护金记录 | 兼顾可用性与唯一性 | 需实现"离线降级" |

**采用 C 模式的具体约定：**
1. 业务系统新建主数据时，先调 Hub `POST` 申领编码；Hub 返回 `<前缀>-<6 位序号>`（如 `CUS-000123`）。
2. Hub 不可达时，系统可以本地建、编码留空，进入"待认领"队列，恢复后补领。**不允许系统自己造编码**。
3. 编码一经发出**永不复用、永不修改**，即使该主数据被停用。
4. 主数据合并（A 合并到 B）必须写别名表 `<域>_alias`，旧编码指向新编码，历史单据仍可解析。**不允许物理删除**。

### 6.3 主数据发布流程

1. 在 Hub「主数据建模」里定义实体与字段，字段名与本规范第 5 节一致。
2. 在 Hub「主数据服务」页面发布为服务，路径用域名单词（`customer`）。
3. 生成 API Key（`md_` 前缀），**一系统一 Key，不共享**，备注按 4.1 命名。
4. 调用方验证 `GET /api/v1/master-data/openapi.json` 能看到该服务再开工。
5. 上线后 Key 权限只读；写操作走业务系统自己的接口，不通过主数据服务。

**调用约定（消费方必须做到）**

| 项 | 要求 |
| --- | --- |
| 超时 | 3 秒 |
| 重试 | 2 次，指数退避（1s / 2s） |
| 缓存 | 本地缓存 5~10 分钟，主数据不是实时数据 |
| 降级 | Hub 不可用时用本地缓存继续跑，记录缺口 |
| 幂等 | 按 `code` upsert，不按 `name` 匹配 |

### 6.4 变更处理

| 变更 | 处理 |
| --- | --- |
| 新增 | 增量同步 + 事件推送（如已启用） |
| 字段修改 | 增量同步，`updated_at` 变更即触发 |
| 停用 | `status` 置停用，**不删行**；消费方不得再选它，但历史单可查 |
| 合并 | 写别名表，旧码指向新码 |
| 拆分 | 新码 + 别名表，原单据不迁移 |

---

## 7. 数据服务与 API Key 管理

| 项 | 规则 |
| --- | --- |
| Key 前缀 | 主数据 `md_`，数据服务 `ds_`（由 Hub 生成，不可自定义） |
| 粒度 | 一个消费方一个 Key；禁止多系统共用 |
| 存储 | 只存消费方服务端环境变量或密钥管理，**禁止写进前端、Git、聊天记录** |
| 轮换 | 90 天一次，旧 Key 保留 7 天双活后吊销 |
| 吊销 | 系统下线或人员离职立即吊销 |
| 审计 | 按 Key 统计调用量、错误率；异常（突增、越权路径）触发告警 |
| 权限 | Key 与「服务路径」绑定，一个 Key 只能访问授权过的服务 |

---

## 8. 事件与实时推送

**当前能力（实测）**：Hub `events` 为**纯出站订阅**（`target_url` + `event_types` + 签名 secret），入站 webhook 接收器尚未实现。内建事件仅 8 种：`metric.published`、`dataset.pinned`、`dashboard.published`、`quality.failed`、`sync.completed`、`sync.failed`、`alert.triggered`、`channel.test`。

**因此现阶段：**
- "业务系统实时推给 Hub" 只能走 Kafka，或等 Hub 定时拉。
- 业务级事件（`mdm.customer.updated` 之类）需要先在 Hub 侧扩展事件目录。

**启用事件订阅后的要求（接收方）**

| 项 | 要求 |
| --- | --- |
| URL | 必须 HTTPS，路径固定 `/api/integration/webhook/{cid}` 这类形式 |
| 验签 | 必须校验签名头，拒绝无签名请求 |
| 幂等 | 用 `event_id` 去重，重复事件直接返回 200 |
| 响应 | 2 秒内返回 200，重业务异步处理 |
| 重试 | 由 Hub 侧退避重试；接收方保证幂等即可，不要自建重试 |

---

## 9. 反向写入（Hub → 业务系统）

只在必须的时候做，且必须满足下列全部条件，否则改为"系统定时来拉"：

1. 系统提供一个专用接收入口（不复用登录接口）。
2. 入口用 HMAC 签名或双向证书鉴权。
3. 入口幂等（带业务唯一键）。
4. 入口返回明确码：`0` 成功、`409` 重复、`4xx` 参数错、`5xx` 可重试。
5. 有接收日志页面，能查到最近 30 天每条推送的结果。
6. Hub 侧不直连业务库写入。

---

## 10. 安全与数据分级

| 级别 | 内容 | 要求 |
| --- | --- | --- |
| L1 公开 | 产品目录、组织架构 | 无限制 |
| L2 内部 | 订单金额、库存 | 按角色授权 |
| L3 敏感 | 客户手机号、身份证、银行账号、合同金额 | 落库即脱敏或加密；展示掩码；导出需审批；调 API 单独授权 |

- 凭据不落代码，落 `.env`（后续迁移到密钥管理）。
- 所有对外接口必须走 HTTPS；内网 HTTP 仅限同机房。
- 每个接入系统登记：责任人、Key、数据级别、最后一次审计日期。

---

## 11. 上线验收清单

接入方与 Hub 侧共同签字，逐项打勾才算完成。

| # | 检查项 | 通过标准 |
| --- | --- | --- |
| 1 | 连通性 | Hub 能稳定连上源（连续 10 次成功） |
| 2 | 全量对账 | 源表行数 = ODS 行数（允许差值为同步期间新增） |
| 3 | 增量追平 | 改一条数据，15 分钟内出现在 ODS |
| 4 | 删除同步 | 逻辑删除能正确同步，不停留在 ODS |
| 5 | 字段完整 | 必填字段空值率 < 1%，无乱码 |
| 6 | 时区一致 | 抽查 3 条记录时间与源库一致（UTC+8） |
| 7 | 主数据编码 | 抽样 10 条，编码格式符合第 6 节 |
| 8 | 告警可用 | 手动断源，5 分钟内收到失败告警 |
| 9 | 权限最小化 | 只读账号/Key 无写权限，越权调用返回 401/403 |
| 10 | 回滚预案 | 能一键停用同步任务，且不影响业务系统 |
| 11 | 文档齐备 | 数据字典、字段映射表、责任人已录入 |
| 12 | 敏感字段 | L3 字段已脱敏或加密，抽查通过 |

---

## 12. 接入工单模板

每个新系统接入先填这张表，填完再动手。

```yaml
system_code: crm                 # 系统代号
system_name: 辰科 CRM
owner: 负责人姓名
env: prod
data_level: L3
authority:                       # 该系统的 SoR 域
  - customer
channels:                        # 采用哪些通道
  - type: db
    host: 104.152.50.98
    port: 3306
    db: crm
    user: hub_ro_crm
  - type: rest
    base_url: https://crm.cenkor.cn/api
    auth: api_key
entities:                        # 要同步的实体
  - name: customer
    source_table: crm_customers
    pk: id
    incremental: updated_at
    primary: true
  - name: customer_contact
    source_table: crm_customer_contacts
    pk: id
    incremental: updated_at
consumes:                        # 需要从 Hub 拿什么
  - service: material
    purpose: 报价选物料
events:
  subscribe: []                  # 需要接收哪些事件
  publish: []                    # 需要向外推哪些事件
```

### 字段映射表（每个实体一张）

| 源字段 | 源类型 | 目标字段 | 目标类型 | 转换规则 | 是否必填 | 敏感级别 |
| --- | --- | --- | --- | --- | --- | --- |
| id | bigint | id | Int64 | 直接 | 是 | L1 |
| name | varchar(100) | name | String | trim | 是 | L2 |
| mobile | varchar(20) | mobile_masked | String | 保留前3后4 | 是 | L3 |
| status | tinyint | status | String | 1→active,0→disabled | 是 | L1 |
| created_at | datetime | created_at | DateTime | 直接（UTC+8） | 是 | L1 |

---

## 13. 当前缺口与待办（诚实记录）

| # | 缺口 | 影响 | 建议动作 | 状态（2026-12-31） |
| --- | --- | --- | --- | --- |
| 1 | 主数据服务 endpoints 为空 | 第 6 节流程无法落地，CRM 拿不到客户编码 | 先在「主数据服务」发布 `customer`，配一个 `md_` Key | **已解决**：已发布 `customer` 服务 |
| 2 | 无入站 webhook 接收器 | 业务系统无法主动推数据，只能拉 | 有秒级需求时再加；现阶段优先 Kafka | 未做 |
| 3 | 事件目录固定 8 种 | 无业务级事件，主数据变更推不出去 | 把事件目录做成库表可扩展 + 增加 `mdm.*` 事件 | 未做 |
| 4 | CRM 无机器凭据（仅 24h JWT） | DataHub 走 rest_api 连不上 CRM | CRM 加服务账号 AppKey/AppSecret | **已解决**：CRM 开放接口 `/api/open/v1` |
| 5 | CRM 3306 对 vm43 不可达 | 库直连走不通 | bgserver 防火墙加白名单 + 建 `hub_ro_crm` | **绕开**：改走 REST 通道，不动防火墙 |
| 6 | 凭据仍在 `.env` | 轮换与审计困难 | 中期迁到密钥管理，短期严格执行 90 天轮换 | 未做（机器凭据已支持接口轮换） |

---

## 15. 实施记录：CRM 首次接入（2026-12-31）

本节是规范的第一个落地样板，后续系统照着这份记录做。

### 15.1 定边界

| 项 | 结论 |
| --- | --- |
| 系统代号 | `crm` |
| SoR 域 | `customer`（客户主数据由 CRM 产生） |
| 通道 | REST（库直连被安全组拦，改走开放接口） |
| 消费 | CRM 反向查 Hub 客户主数据，用于建档查重与编码回填 |

### 15.2 CRM 侧改动（开源主干，已提交）

| 改动 | 位置 | 说明 |
| --- | --- | --- |
| 机器凭据 | `ck_settings` 的 `OPEN_APP_KEY` / `OPEN_APP_SECRET` | 管理员可生成/轮换，明文只返回一次 |
| 开放接口 | `app/api/open/v1.py` | `GET /api/open/v1/ping`、`GET /api/open/v1/customers`（支持 `updated_since` 增量）、`GET /api/open/v1/openapi.json` |
| 凭据管理 | `GET /api/open/admin/credentials`、`POST /api/open/admin/credentials/rotate` | 需 `setting.manage` 权限 |
| 主数据编码字段 | `crm_customers.md_code`（迁移 `20261231_01`） | 与 Hub 主数据 `code` 对应 |
| 编码回填 | `POST /api/customers/{id}/claim-md-code`、`POST /api/customers/md-codes/claim-batch` | 按名称匹配 Hub 主数据并回填 |
| 建档查重 | 创建客户时按 `check_on_create` 开关执行 | Hub 不可达时静默跳过，绝不阻断建档 |
| 连接器 | `app/integration/connectors/datahub.py`（`driver_type=datahub`） | 只做读主数据，不推送订单 |

### 15.3 Hub 侧配置

| 对象 | 值 |
| --- | --- |
| 域 | `customer`（客户主数据） |
| 模型 | `customer`（13 个字段，已发布） |
| 编码方案 | `customer_code`：`CUS-` + 6 位流水，永不复用 |
| 主数据服务 | `https://datahub.dev.cenkor.site/api/v1/master-data/api/customer`，Key 前缀 `md_` |
| 已导入记录 | CRM 存量 10 条客户，编码 `CUS-000001` ~ `CUS-000010` |

### 15.4 联调结果

| 检查项 | 结果 |
| --- | --- |
| CRM 开放接口鉴权 | 无 Key → 401；带 Key → 200 |
| Hub 主数据服务鉴权 | 无 Key → 401；带 Key → 200 |
| CRM → Hub 连通 | `连接成功，已发现主数据服务：customer` |
| 编码回填 | 10 条全匹配，`matched=10 missed=0` |
| 建档查重 | 重名客户返回 409 并带出 Hub 编码；不重名正常创建 |

### 15.5 剩余动作

1. ~~CRM 后端重启~~ —— 已于 2026-12-31 18:20 重启，生产接口与连接器全部生效。
2. ~~Hub 侧把 CRM 客户同步进 ODS~~ —— 已落地，见 15.6。
3. ~~`check_on_create` 只有连接配置开关~~ —— 已做进控制台，见 15.8。
4. ~~增量通道没接~~ —— 已接，见 15.7。
5. 事件推送链路仍未做（入站 webhook 接收器 + `mdm.*` 业务事件），需要时再补。

### 15.6 ODS 落地：CRM 客户 → `datahub_ods.crm_customer`

「往上走」那一半走通了：Hub 定时把 CRM 客户拉进 ODS，业务系统零改动，只开一个只读接口。

| 对象 | 值 |
| --- | --- |
| 数据源 | `crm`（`rest_api`），域名 `customer`，id=75 |
| 连接 | `default`（id=69）：`base_url=https://crm.cenkor.cn`，`resource=api/open/v1/customers`，`auth_type=api_key` + 附加请求头 `X-App-Secret`，`record_path=data.items`，`total_path=data.total`，分页 `page/page_size=200` |
| 同步任务 | `crm_customer_to_ods`（id=122），`full`，每日 02:00（`0 2 * * *`），写 `datahub_ods.crm_customer`，批 500 行，超时 600s |
| 字段类型 | `type_hints`：`id/owner_id` → `Int64`，`created_at/updated_at` → `DateTime`，其余字符串 |
| ODS 表 | `ReplacingMergeTree(updated_at)`，`ORDER BY id`，按月分区，`TTL updated_at + 12 MONTH` |
| 数据血缘 | `crm.customers`（source）→ `sync:crm_customer_to_ods` → `datahub_ods.crm_customer`（ods），`/api/v1/lineage/rebuild` 已收录 |
| 资产目录 | 三类资产已进「数据地图」：`source/crm.customers`、`source/sync:crm_customer_to_ods`、`ods/datahub_ods.crm_customer` |

实测结果（2026-12-31）：

| 检查项 | 结果 |
| --- | --- |
| 连接器自测 | `请求成功，样本记录 1 条`（585 ms） |
| 首次同步 | `success`，读 10 写 10 |
| 重跑幂等 | 原始行 20、`FINAL` 后 10 —— 同 `id` 按 `updated_at` 去重，重复跑不会翻倍 |
| 类型正确性 | `owner_id` 为 `Nullable(Int64)`（CRM 里部分客户无负责人），时间列为 `DateTime` 而非字符串 |

### 15.7 增量同步：把「页号游标」换成「时间水位」

原来 REST 连接器的增量游标取的是「页号」（`1`、`2`、`3`），传给 `updated_since` 完全是错的，所以这条链路只能全量。今天补上了。

| 项 | 说明 |
| --- | --- |
| 新配置 | `config.incremental.cursor_field`（如 `updated_at`）：每批取该列最大值作为游标 |
| 游标格式 | 时间统一 `YYYY-MM-DD HH:MM:SS`，与 CRM `updated_since` 约定一致 |
| 兼容 | 不配 `cursor_field` 时退回原「分页游标」行为，已有任务不受影响 |
| 列标记 | 该列自动 `is_cursor=True`，引擎增量任务据此认游标键 |
| 表单 | 连接表单新增「增量参数名」「增量游标字段」两个输入 |

任务改为增量：`crm_customer_to_ods` 的 `mode` 由 `full` 改为 `incremental`，`incremental = {"param": "updated_since", "cursor_field": "updated_at"}`。

实测（2026-12-31 / 2027-01-01）：

| 场景 | 结果 |
| --- | --- |
| 首次（游标为空） | `success` 读 10 写 10，游标推进到 `2026-12-31 17:18:05` |
| 第二轮（用上次游标） | `success` 读 10 写 10，游标不变 |
| 游标人为推到 `2027-01-01 00:00:00` | `success` 读 0 写 0 —— 证明参数真的传到源端并生效 |
| 清空游标重跑 | `success` 读 10 写 10，游标回到 `2026-12-31 17:18:05` |

**要知道的细节**：CRM 侧用 `updated_at >= since` 过滤（不是 `>`），所以「正好等于水位」的那批记录每轮都会被重拉一遍；这里 10 条客户的 `updated_at` 恰好同秒，于是每轮都读 10 行。写入侧靠 `ReplacingMergeTree(updated_at)` 按 `id` 去重，不会产生重复数据，但如果源端某秒内记录很多，会有一点白拉的开销。真要抠这个，得让源端支持 `>` 或加 `(updated_at, id)` 复合水位。

### 15.8 CRM 控制台落地（前端）

之前这些能力只能靠接口和改配置来用，现在进了界面。CRM 前端是 Vue3 + Element Plus，`nginx` 直接指向 `frontend/dist` 静态直出，不重启后端。

| 页面 | 新增 | 说明 |
| --- | --- | --- |
| 客户管理 | 「中台编码」列 | 有编码显示编码，没有显示「未认领」标签 |
| 客户管理 | 工具栏「回填中台编码」 | 批量按名称对齐，调 `POST /api/customers/md-codes/claim-batch`（limit 1000），提示回填/未匹配条数 |
| 客户管理 | 行内「认领编码」 | 未认领的行才出现，调 `POST /api/customers/{id}/claim-md-code` |
| 外部连接 | 鉴权方式加「API Key」 | datahub 驱动用 `X-API-Key` 鉴权，原来选项里没有，选不到就没法配 |
| 外部连接 | 主数据服务 / 建档前查重 | 写进连接的 `config_json`（`service_path`、`check_on_create`），列表加「中台查重」状态列 |
| 外部连接 | 开放接口凭据面板 | 掩码展示 AppKey/AppSecret；「生成 / 轮换」后新凭据明文只显示一次并可一键复制 |

顺手修了一个会咬人的后端问题：`PUT /api/integration/connections/{id}` 原来无条件用请求体覆盖 `config_json`，编辑 datahub 连接时会把 `service_path`、`check_on_create` 悄悄抹掉。现在请求体不带 `config_json` 就保留原值。

发布方式：`cd frontend && npm run build-only`（vite 构建，约 3 秒），产物直接进 `dist/`，刷新浏览器即可。前端改动不需要重启后端；**`connections.py` 那处小修要重启 CRM 后端才生效**（新前端会显式回传 `config_json`，所以即使没重启也不会再丢配置）。

提交：`cenkor-crm` `ea7cdbc`（另把 `*.bak.*` 加进 `.gitignore`，补丁备份不再污染工作区）。

#### 为此补的两个连接器能力（`cenkor-datahub` 主干）

| 改动 | 位置 | 说明 |
| --- | --- | --- |
| 多请求头凭据 | `app/connector/builtin/rest_api.py`、`app/connector/ui_schema.py` | `secret.headers` 与 `config.headers` 合并发送，表单新增「附加请求头 JSON」；凭据走 AES-GCM 加密的 `secret_json_enc`，不进 `config_json` 明文 |
| 类型推断 + 按列指定类型 | `app/connector/builtin/rest_api.py` | 原来只看第一条记录推断列类型，首行该字段为空就被判成字符串，后续整数写库报 `object of type 'int' has no len()`。改为前 50 行联合推断（同族取族、数值混用取 `Float64`、跨族退回 `String`），并支持 `config.type_hints` 显式指定列类型 |
| 字符串列写入兜底 | `app/worker/sink.py` | 目标列为字符串族时把 int/float 值强转字符串，单条异常数据不再拖垮整批 |

> 注意：这两处是后端代码改动，`datahub-api` / `datahub-worker` 两个 systemd 服务重启后才在运行进程生效；改之前跑的定时任务会继续用老连接器。

---

## 14. 变更记录

| 日期 | 版本 | 变更 | 人 |
| --- | --- | --- | --- |
| 2026-12-31 | v1.0 | 首版，依据 DataHub v0.4.x 实测能力编写 | — |
| 2026-12-31 | v1.1 | 增加第 15 节 CRM 首次接入实施记录；更新缺口状态 | — |
| 2026-12-31 | v1.2 | 增加 15.6 ODS 落地（`crm_customer_to_ods`）；补 REST 连接器多请求头、类型推断与写入兜底 | — |
| 2027-01-01 | v1.3 | 增加 15.7 增量同步（时间水位）、15.8 CRM 控制台落地 | — |

