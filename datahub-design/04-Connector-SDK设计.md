# 04 · Connector SDK 设计

> 版本：v1.0 · 2026-12-21
> 归属：开源仓 `backend/app/connector/`（SDK 与 5 个内置连接器全部开源）
> 依赖：[02](02-数据库设计-开源基础表.md) 的 `data_source/data_connection/sync_job/sync_run/sync_cursor`；[03](03-数据库设计-闭源语义治理表.md) 的 ODS 表约定
> 关键约束：**纯 Python、无 Docker 依赖、三形态行为一致**

---

## 1. 设计目标与不做什么

| 目标 | 说明 |
|---|---|
| 三形态统一 | 连接器只是 Python 模块，进程怎么拉起与它无关 |
| 可外部贡献 | 第三方把 `.py` 丢进 `backend/extensions/<key>/connectors/` 即可注册 |
| 幂等可重跑 | 任何一次失败都能按 `_batch_id`/游标重跑而不产生脏数据 |
| 显式类型映射 | 源类型 → 目标 ClickHouse 类型必须有一张可审计的映射表 |

**不做**：不做图形化映射编排引擎；不做 dbt 能做的转换（连接器只负责"原样搬运 + 类型规范化"）；首版不实现 Redpanda 事件订阅（仅保留接口）。

---

## 2. 抽象基类

```python
# backend/app/connector/base.py
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Iterable, Iterator, Sequence


@dataclass(frozen=True)
class ColumnSpec:
    """源端列描述。"""
    name: str
    source_type: str            # 源库原始类型，如 varchar(64) / bigint
    target_type: str            # 映射后的 ClickHouse 类型，如 String / Int64
    nullable: bool = True
    is_cursor: bool = False     # 是否可作为增量游标


@dataclass
class ExtractBatch:
    """一次抽取的批次结果。"""
    table: str
    columns: Sequence[ColumnSpec]
    rows: list[dict[str, Any]]
    cursor_value: str = ""       # 本批结束时的游标值
    meta: dict[str, Any] = field(default_factory=dict)   # binlog file/pos、分页 token


class ConnectorError(Exception):
    """连接器统一异常，code 见第 6 节错误码表。"""
    def __init__(self, code: str, message: str, retryable: bool = False):
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


class BaseConnector(ABC):
    """所有连接器必须实现的契约。"""

    #: 连接器类型标识，与 data_source.source_type 一致
    type_key: str = ""
    #: 声明支持的同步模式
    supported_modes: tuple[str, ...] = ("full",)
    #: 单批最大行数上限（超过由引擎切分）
    max_batch_rows: int = 50000

    def __init__(self, config: dict[str, Any], secret: dict[str, Any]):
        self.config = config
        self.secret = secret

    # ---------- 生命周期 ----------
    @abstractmethod
    def test_connection(self) -> dict[str, Any]:
        """返回 {"ok": bool, "latency_ms": int, "message": str, "server_version": str}。"""

    @abstractmethod
    def discover_schema(self, table: str | None = None) -> list[ColumnSpec]:
        """探测表结构；table 为空时返回全部可见表。

        注意：只需返回列的元信息，不返回数据。
        """

    # ---------- 抽取 ----------
    @abstractmethod
    def extract_full(self, table: str, batch_size: int) -> Iterator[ExtractBatch]:
        """全量抽取：按主键/分区切片迭代产出批次，由引擎逐批写入 ODS。"""

    def extract_incremental(
        self, table: str, cursor: dict[str, Any], batch_size: int
    ) -> Iterator[ExtractBatch]:
        """增量抽取：cursor 来自 sync_cursor（cursor_key/cursor_value/meta_json）。

        默认实现直接抛 NotImplementedError，由支持增量的连接器覆写。
        """
        raise ConnectorError("E_UNSUPPORTED_MODE", f"{self.type_key} 不支持 incremental")

    # ---------- 游标 ----------
    def cursor_keys(self) -> list[str]:
        """可用于增量游标的候选字段（按优先级）。"""
        return ["updated_at", "id"]

    def close(self) -> None:
        """释放连接资源；引擎在任务结束时必调。"""
```

**契约要点**

| 项 | 约定 |
|---|---|
| 抽取值类型 | 只能返回 `str/int/float/Decimal/bool/datetime/date/None`；`bytes` 需转 base64 字符串 |
| 时间 | 一律返回带时区的 `datetime`（`tzinfo=Asia/Shanghai` 或源端时区，转换在引擎侧统一） |
| 批次大小 | 连接器可自行减小批，但不得超过引擎给定 `batch_size` |
| 幂等 | 同一 `(table, cursor_value)` 重复抽取必须产出相同数据（不依赖随机/now()） |
| 异常 | 必须抛 `ConnectorError`；不捕获后静默返回空批次 |

---

## 3. 内置连接器规格

### 3.1 `mysql`（含 CDC）

| 项 | 值 |
|---|---|
| `type_key` | `mysql` |
| `supported_modes` | `full` / `incremental` / `cdc` |
| 依赖 | `pymysql`、`pymysqlreplication`（CDC）、`cryptography` |
| CDC 语义 | 轮询 binlog（默认 5s 一批），按 `sync_cursor.meta_json={file,pos}` 续传；只解码 `WriteRowsEvent/UpdateRowsEvent` |
| 增量语义 | `WHERE {cursor_key} > %s ORDER BY {cursor_key} LIMIT n` |

`config_json` 结构：

```json
{
  "host": "10.0.0.12",
  "port": 3306,
  "database": "cenkor_mes",
  "charset": "utf8mb4",
  "connect_timeout": 10,
  "read_timeout": 120,
  "server_id": 6101,
  "include_tables": ["work_order", "production_report"],
  "exclude_tables": ["sys_log"],
  "tls": false
}
```

`secret_json`（加密存储）：

```json
{"user": "datahub_ro", "password": "******"}
```

**硬性要求**：账号必须为只读（`SELECT, REPLICATION SLAVE, REPLICATION CLIENT`）；`server_id` 必须全局唯一（建议 `6100 + 序号`），否则从库复制冲突。

### 3.2 `postgres`

| 项 | 值 |
|---|---|
| `type_key` | `postgres` |
| `supported_modes` | `full` / `incremental` / `cdc` |
| 依赖 | `psycopg[binary]` |
| CDC 语义 | 逻辑复制槽（`pgoutput`），需 `wal_level=logical`；首版以**增量轮询为主**，逻辑复制作为可选开关 `cdc_enabled` |
| 增量语义 | 同 mysql，游标默认 `updated_at` |

```json
{
  "host": "127.0.0.1",
  "port": 5432,
  "database": "cenkor_admin",
  "schema": "public",
  "sslmode": "prefer",
  "cdc_enabled": false,
  "slot_name": "datahub_slot",
  "publication": "datahub_pub"
}
```

### 3.3 `rest_api`

| 项 | 值 |
|---|---|
| `type_key` | `rest_api` |
| `supported_modes` | `full` / `incremental` |
| 依赖 | `httpx` |
| 分页 | `page`（页码）/ `offset` / `cursor` 三种策略，由 `pagination.type` 指定 |
| 限流 | `rate_limit_qps`，引擎内置令牌桶；429 按 `Retry-After` 退避 |

```json
{
  "base_url": "https://mes.example.com/openapi",
  "resource": "/v1/work-orders",
  "method": "GET",
  "auth_type": "bearer",
  "pagination": {"type": "page", "page_param": "page", "size_param": "size", "size": 200, "start": 1},
  "record_path": "data.items",
  "total_path": "data.total",
  "incremental": {"param": "updated_after", "format": "iso8601"},
  "field_mapping": {"orderNo": "order_no", "qty": "plan_qty"},
  "rate_limit_qps": 5,
  "timeout_seconds": 30
}
```

`secret_json`：`{"token": "...", "api_key": "...", "basic": {"user": "", "password": ""}}`（按 `auth_type` 取用）。

### 3.4 `csv` / 3.5 `excel`

| 项 | csv | excel |
|---|---|---|
| `type_key` | `csv` | `excel` |
| `supported_modes` | `full` | `full` |
| 依赖 | 标准库 `csv` | `openpyxl` |
| 来源 | MinIO 对象（`object_key`）或 `DATA_DIR/lake/uploads/` 本地路径 | 同左 |
| 编码 | `encoding`（默认 `utf-8-sig`，兼容 Excel 导出） | — |
| 表头 | `has_header=true`；`header_map` 覆盖列名 | `sheet_name`、`header_row` |
| 类型推断 | 全部按字符串读入，`type_hints` 指定强转（`int/decimal/date`） | 同左 |

```json
{
  "object_key": "uploads/2026/12/work_order_20261220.csv",
  "encoding": "utf-8-sig",
  "delimiter": ",",
  "has_header": true,
  "header_map": {"工单号": "order_no", "完工数量": "finished_qty"},
  "type_hints": {"finished_qty": "decimal", "planned_start": "datetime"}
}
```

**手工录入兜底**：CSV 上传即是一个连接器任务（`mode=full`），不允许绕过 ODS 直接写 DWS。

---

## 4. 注册与发现

```python
# backend/app/connector/registry.py
from typing import TypeVar

_REGISTRY: dict[str, type["BaseConnector"]] = {}


def register(cls: type["BaseConnector"]) -> type["BaseConnector"]:
    """类装饰器：注册连接器。重复 type_key 直接报错（不允许静默覆盖）。"""
    key = cls.type_key
    if not key:
        raise ValueError(f"{cls.__name__} 缺少 type_key")
    if key in _REGISTRY:
        raise ValueError(f"连接器 type_key 冲突: {key}")
    _REGISTRY[key] = cls
    return cls


def get(type_key: str) -> type["BaseConnector"]:
    if type_key not in _REGISTRY:
        raise ConnectorError("E_UNKNOWN_CONNECTOR", f"未注册的连接器: {type_key}")
    return _REGISTRY[type_key]


def list_all() -> dict[str, dict]:
    """供 /api/v1/sources/connectors 返回：type_key/支持模式/是否第三方。"""
```

- 内置连接器在 `backend/app/connector/builtin/__init__.py` 中显式 import 触发注册。
- 第三方：扩展包目录下 `connectors/*.py`，扩展 `on_startup` 时由 loader 逐个 `_load_module` 后注册（复用第 10 节的按路径加载函数）。
- 发现接口：`GET /api/v1/sources/connectors` 返回全部可用类型及 `supported_modes`（前端据此渲染表单）。

---

## 5. 执行引擎（worker）

```
scheduler(Dagster) 触发 job_key = sync:{sync_job.key}
        ▼
worker 取任务 → 读 data_connection(config+secret) → 实例化 Connector
        ▼
建立 sync_run(status=running)  ──────────────────────────────┐
        ▼                                                    │
按 mode 迭代 ExtractBatch                                    │
        ▼                                                    │
规范化行（类型/时区/空值/列名映射） → 补 _batch_id/_source_table/_ingested_at
        ▼                                                    │
写入 ClickHouse ODS（批量 INSERT，批上限 10000 行）            │
        ▼                                                    │
每批成功后 upsert sync_cursor（同事务内不跨库，CH 写成功后再更新 PG）
        ▼                                                    │
结束 → sync_run(status=success/failed/partial) + rows_read/written ┘
```

**关键规则**

1. **先写 ODS 再推进游标**：游标落后只会重跑（幂等），游标超前会丢数。
2. `partial`：至少一批失败但已有批次写入且游标已推进 → 记 `partial` 并告警，下次从游标继续。
3. 单任务并发度 1（同一 `sync_job` 同时只允许一个 running 的 `sync_run`，重复触发直接跳过并记日志）。
4. 大批量按 `max_batch_rows` 切分，写入超时（默认 60s/批）时自动减半重试一次，仍失败则中止本批。
5. 目标表不存在时自动建表（DDL 由 `ColumnSpec.target_type` 生成，遵循 03 篇 6.2 的引擎与元数据列约定）。

**重试策略**

| 错误类别 | 处理 |
|---|---|
| `retryable=true`（网络抖动、429、锁等待） | 指数退避 3 次：2s / 8s / 30s |
| 认证失败、表不存在、类型不兼容（`retryable=false`） | 立即失败，`sync_run.error_msg` 写可读原因 |
| ClickHouse 写入失败 | 整批重试一次；仍失败则删该 `_batch_id` 已写部分后终止 |

---

## 6. 错误码表

| code | 含义 | retryable | 前端提示 |
|---|---|---|---|
| `E_UNKNOWN_CONNECTOR` | 未注册的连接器类型 | 否 | 检查扩展是否启用 |
| `E_CONN_REFUSED` | 连接被拒/超时 | 是 | 检查网络与端口 |
| `E_AUTH_FAILED` | 账号或密码错误 | 否 | 重新填写凭据 |
| `E_PERMISSION_DENIED` | 无源表读权限 | 否 | 检查只读账号授权 |
| `E_TABLE_NOT_FOUND` | 源表不存在 | 否 | 检查表名/库名 |
| `E_SCHEMA_DRIFT` | 源表结构与已建 ODS 不一致 | 否 | 需人工确认后重建目标表 |
| `E_UNSUPPORTED_MODE` | 该连接器不支持所选模式 | 否 | 改选模式 |
| `E_RATE_LIMITED` | 触发源接口限流 | 是 | 降低 QPS 或错峰 |
| `E_TYPE_UNSUPPORTED` | 源类型无法映射 | 否 | 在 `type_hints` 指定或排除该列 |
| `E_SINK_WRITE_FAILED` | ClickHouse 写入失败 | 是 | 检查 CH 磁盘/权限 |
| `E_CONFIG_INVALID` | config/secret 校验不通过 | 否 | 按 schema 报错字段修正 |

错误对象统一结构：`{"code": "...", "message": "...", "retryable": bool, "table": "...", "batch": 3}`。

---

## 7. 类型映射表（MySQL/PG → ClickHouse）

| 源类型（MySQL） | 源类型（PG） | ClickHouse |
|---|---|---|
| `tinyint(1)` | `boolean` | `Bool` |
| `tinyint/smallint` | `smallint` | `Int16` |
| `int/mediumint` | `integer` | `Int32` |
| `bigint` | `bigint` | `Int64` |
| `decimal(p,s)` | `numeric(p,s)` | `Decimal(p,s)`（p>18 时 `Decimal256`） |
| `float/double` | `real/double precision` | `Float64` |
| `varchar/char/text` | `varchar/text` | `String` |
| `date` | `date` | `Date` |
| `datetime/timestamp` | `timestamp` | `DateTime`（统一 `Asia/Shanghai`） |
| `json` | `jsonb` | `String`（原样 JSON 文本，解析放 DWD） |
| `blob/binary` | `bytea` | `String`（base64） |
| 其他 | 其他 | 报 `E_TYPE_UNSUPPORTED`，需在 `type_hints` 显式指定 |

**空值**：ClickHouse 默认列非 Nullable；引擎按 `ColumnSpec.nullable` 生成 `Nullable(T)`。主键/游标列强制非 Nullable。

---

## 8. MES 三种接入方式在 SDK 中的落法

| 方式 | 连接器配置 | 首版状态 | 前置条件 |
|---|---|---|---|
| 只读从库 CDC | `mysql` + `mode=cdc` + `server_id` | **支持** | 客户开只读账号 + binlog `ROW` |
| 只读从库批量 | `mysql` + `mode=incremental`，游标 `updated_at` | **支持** | 同上（无需 binlog） |
| 开放 API 拉取 | `rest_api` + `pagination=page/cursor` | **支持** | MES 提供只读 OpenAPI |
| 事件订阅 | `redpanda` 连接器 | **预留**（`supported_modes=('cdc',)`，实现留空并抛 `E_UNSUPPORTED_MODE`） | MES 侧改造 |

---

## 9. 新增连接器的最小步骤（写进 `docs/CONNECTOR-DEV.md`）

1. 新建 `backend/extensions/<ext_key>/connectors/<name>.py`。
2. 继承 `BaseConnector`，填 `type_key`、`supported_modes`，实现 `test_connection/discover_schema/extract_full`。
3. 用 `@register` 装饰类；在扩展 `manifest.json` 的 `hooks` 中声明 `on_startup`，在其中 import 该模块。
4. 在扩展目录 `tests/test_connector_<name>.py` 写 3 条测试：连接失败、正常抽取 1 批、类型不兼容报错。
5. `python scripts/lint-connectors.py` 校验：`type_key` 唯一、无 `print`、无裸 `except:`、返回类型符合契约。
6. 三形态冒烟：至少宝塔形态跑一次 `full` 模式同步到 ODS。

---

## 10. 三形态一致性检查项

| 检查 | 判据 |
|---|---|
| 无 Docker 依赖 | `grep -r "docker" backend/app/connector/` 无命中（注释除外） |
| 无硬编码路径 | 所有落地路径来自 `DATA_DIR`/`MINIO_*` 配置 |
| 无本地时区假设 | 只用 `ZoneInfo("Asia/Shanghai")`，不调 `datetime.now()` 裸用 |
| 依赖可 pip 安装 | 全部在 `requirements.txt` 内，无系统包依赖（`psycopg[binary]` 已含二进制） |
| 冒烟可自动化 | `python -m app.connector.selftest --type mysql --config <file>` 输出 JSON 结果 |
