"""Connector SDK 抽象基类与数据契约（04 篇第 2 节）。"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
import threading
from typing import Any, Callable, Iterator, Sequence


@dataclass(frozen=True)
class ColumnSpec:
    """源端列描述。"""

    name: str
    source_type: str  # 源库原始类型，如 varchar(64) / bigint
    target_type: str  # 映射后的 ClickHouse 类型，如 String / Int64
    nullable: bool = True
    is_cursor: bool = False  # 是否可作为增量游标


@dataclass
class ExtractBatch:
    """一次抽取的批次结果。"""

    table: str
    columns: Sequence[ColumnSpec]
    rows: list[dict[str, Any]]
    cursor_value: str = ""  # 本批结束时的游标值
    meta: dict[str, Any] = field(default_factory=dict)  # binlog file/pos、分页 token
    #: 与 rows 等长的行级操作：upsert / delete；缺省或空表示全部 upsert（兼容 full/incremental）
    ops: list[str] = field(default_factory=list)


class ConnectorError(Exception):
    """连接器统一异常，code 见 04 篇第 6 节错误码表。"""

    def __init__(self, code: str, message: str, retryable: bool = False):
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "retryable": self.retryable}


class BaseConnector(ABC):
    """所有连接器必须实现的契约。"""

    #: 连接器类型标识，与 data_source.source_type 一致
    type_key: str = ""
    #: 声明支持的同步模式
    supported_modes: tuple[str, ...] = ("full",)
    #: 单批最大行数上限（超过由引擎切分）
    max_batch_rows: int = 50000
    #: 供发现接口展示的中文说明
    description: str = ""

    def __init__(self, config: dict[str, Any], secret: dict[str, Any]):
        self.config = config or {}
        self.secret = secret or {}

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

    def extract_cdc(
        self, table: str, cursor: dict[str, Any], batch_size: int
    ) -> Iterator[ExtractBatch]:
        """CDC 抽取：默认不支持，由支持 CDC 的连接器覆写。"""
        raise ConnectorError("E_UNSUPPORTED_MODE", f"{self.type_key} 不支持 cdc")

    def cdc_initial_checkpoint(self, table: str) -> dict[str, Any]:
        """返回 CDC 首次启动时的起始断点（默认空 = 由连接器按自身默认策略决定）。

        MySQL 默认返回当前 binlog 末位（只捕获任务创建后的变更，避免重放历史）；
        PostgreSQL 返回当前 WAL LSN；Kafka 返回空（按 auto_offset_reset 决定）。
        """
        return {}

    def stream_cdc(
        self,
        table: str,
        cursor: dict[str, Any],
        batch_size: int,
        *,
        stop_event: threading.Event | None = None,
        idle_callback: Callable[[], None] | None = None,
    ) -> Iterator[ExtractBatch]:
        """持续 CDC 流（P1-6）：默认循环调用 extract_cdc，空闲时按轮询间隔休眠。

        cursor 为调用方持有的可变 dict，消费方每写入一批 ODS 后更新 cursor["meta_json"]，
        下一轮 extract_cdc 即从新断点继续；连接/协议异常向上抛出，由监听进程退避重连。
        """
        stop = stop_event or threading.Event()
        poll = max(0.05, float(self.config.get("cdc_poll_interval_sec", 0.4) or 0.4))
        while not stop.is_set():
            produced = False
            for batch in self.extract_cdc(table, cursor, batch_size):
                produced = True
                yield batch
                if stop.is_set():
                    break
            if stop.is_set():
                break
            if not produced:
                if idle_callback is not None:
                    idle_callback()
                stop.wait(poll)

    # ---------- 游标 ----------
    def cursor_keys(self) -> list[str]:
        """可用于增量游标的候选字段（按优先级）。"""
        return ["updated_at", "id"]

    def close(self) -> None:
        """释放连接资源；引擎在任务结束时必调。"""
