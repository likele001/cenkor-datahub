"""MongoDB 连接器：full / incremental（集合=表，游标字段可选 _id/updated_at 等）。"""
from __future__ import annotations

import time
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Iterator

from app.connector.base import BaseConnector, ColumnSpec, ConnectorError, ExtractBatch
from app.connector.registry import register
from app.connector.typemap import normalize_value

try:  # 驱动按需安装；未安装时给出明确错误
    import pymongo
    from bson import Decimal128, ObjectId
except ImportError:  # pragma: no cover - 环境缺依赖时走报错分支
    pymongo = None  # type: ignore[assignment]
    Decimal128 = None  # type: ignore[assignment]
    ObjectId = None  # type: ignore[assignment]


def _is_oid(value: Any) -> bool:
    return ObjectId is not None and isinstance(value, ObjectId)


def _is_decimal128(value: Any) -> bool:
    return Decimal128 is not None and isinstance(value, Decimal128)


def _map_exception(exc: Exception) -> ConnectorError:
    msg = str(exc)
    lowered = msg.lower()
    if "authentication failed" in lowered or "auth failed" in lowered:
        return ConnectorError("E_AUTH_FAILED", f"MongoDB 账号或密码错误: {msg}")
    if "not authorized" in lowered or "unauthorized" in lowered:
        return ConnectorError("E_PERMISSION_DENIED", f"MongoDB 权限不足: {msg}")
    if "timeout" in lowered or "server selection" in lowered or "connection" in lowered:
        return ConnectorError("E_CONN_REFUSED", f"MongoDB 连接失败: {msg}", retryable=True)
    return ConnectorError("E_CONN_REFUSED", f"MongoDB 错误: {msg}", retryable=True)


def _infer_ch_type(value: Any) -> str:
    if isinstance(value, bool):
        return "Bool"
    if isinstance(value, int):
        return "Int64"
    if isinstance(value, float):
        return "Float64"
    if _is_decimal128(value):
        return "Decimal(18,4)"
    if isinstance(value, datetime):
        return "DateTime"
    if isinstance(value, date):
        return "Date"
    return "String"


def _norm_mongo(value: Any) -> Any:
    if _is_oid(value):
        return str(value)
    if _is_decimal128(value):
        try:
            return value.to_decimal()
        except Exception:  # noqa: BLE001
            return str(value)
    return normalize_value(value)


def _cursor_str(value: Any) -> str:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return "" if value is None else str(value)


def _coerce_cursor(field_type: str, last_value: str) -> Any:
    """把持久化的字符串游标还原为源字段类型，避免比较失败。"""
    if last_value == "":
        return last_value
    try:
        if field_type == "oid" and ObjectId is not None:
            return ObjectId(last_value)
        if field_type == "datetime":
            text_value = last_value.replace("Z", "+00:00")
            return datetime.fromisoformat(text_value)
        if field_type == "int":
            return int(last_value)
        if field_type == "float":
            return float(last_value)
        if field_type == "decimal":
            return Decimal(last_value)
    except (ValueError, InvalidOperation, TypeError):
        return last_value
    return last_value


def _field_kind(value: Any) -> str:
    if _is_oid(value):
        return "oid"
    if isinstance(value, datetime):
        return "datetime"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "float"
    if _is_decimal128(value):
        return "decimal"
    return "str"


@register
class MongoConnector(BaseConnector):
    type_key = "mongodb"
    supported_modes = ("full", "incremental")
    description = "MongoDB 集合同步（全量 / 增量游标）"
    max_batch_rows = 50000

    @property
    def _database(self) -> str:
        return self.config.get("database") or ""

    def _client(self):
        if pymongo is None:
            raise ConnectorError("E_CONFIG_INVALID", "未安装 pymongo 驱动，请先安装 requirements.txt")
        cfg = self.config
        if not cfg.get("uri") and not self._database:
            raise ConnectorError("E_CONFIG_INVALID", "mongodb config 缺少 database（或 uri）")
        timeout_ms = int(float(cfg.get("connect_timeout", 5)) * 1000)
        try:
            if cfg.get("uri"):
                return pymongo.MongoClient(str(cfg["uri"]), serverSelectionTimeoutMS=timeout_ms)
            kwargs: dict[str, Any] = {"serverSelectionTimeoutMS": timeout_ms}
            user = self.secret.get("user") or cfg.get("user")
            if user:
                kwargs["username"] = str(user)
                kwargs["password"] = str(self.secret.get("password", ""))
                kwargs["authSource"] = str(cfg.get("auth_source") or self._database)
            return pymongo.MongoClient(
                host=str(cfg.get("host") or "127.0.0.1"),
                port=int(cfg.get("port", 27017)),
                **kwargs,
            )
        except ConnectorError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _map_exception(exc) from exc

    def cursor_keys(self) -> list[str]:
        return ["updated_at", "created_at", "_id"]

    def test_connection(self) -> dict[str, Any]:
        started = time.perf_counter()
        client = self._client()
        try:
            info = client.server_info()
            version = str(info.get("version", ""))
        except ConnectorError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _map_exception(exc) from exc
        finally:
            try:
                client.close()
            except Exception:  # noqa: BLE001
                pass
        return {
            "ok": True,
            "latency_ms": int((time.perf_counter() - started) * 1000),
            "message": "连接成功",
            "server_version": f"MongoDB {version}".strip(),
        }

    def discover_schema(self, table: str | None = None) -> list[ColumnSpec]:
        client = self._client()
        try:
            db = client[self._database]
            if table is None:
                names = sorted(db.list_collection_names())
                return [
                    ColumnSpec(name=n, source_type="collection", target_type="String", nullable=False)
                    for n in names
                ]
            if table not in db.list_collection_names():
                raise ConnectorError("E_TABLE_NOT_FOUND", f"MongoDB 集合不存在: {table}")
            sample = db[table].find_one({})
            if not sample:
                return []
            candidates = set(self.cursor_keys())
            specs: list[ColumnSpec] = []
            for key, value in sample.items():
                target = _infer_ch_type(value)
                is_cursor = key in candidates and target in (
                    "Int16", "Int32", "Int64", "Date", "DateTime",
                )
                specs.append(
                    ColumnSpec(
                        name=str(key),
                        source_type=type(value).__name__,
                        target_type=target,
                        nullable=not is_cursor,
                        is_cursor=is_cursor,
                    )
                )
            return specs
        except ConnectorError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _map_exception(exc) from exc
        finally:
            try:
                client.close()
            except Exception:  # noqa: BLE001
                pass

    def extract_full(self, table: str, batch_size: int) -> Iterator[ExtractBatch]:
        size = min(int(batch_size), self.max_batch_rows)
        columns = self.discover_schema(table)
        client = self._client()
        try:
            coll = client[self._database][table]
            batch: list[dict[str, Any]] = []
            for doc in coll.find({}).batch_size(size):
                batch.append({k: _norm_mongo(v) for k, v in doc.items()})
                if len(batch) >= size:
                    yield ExtractBatch(table=table, columns=columns, rows=batch, cursor_value="")
                    batch = []
            if batch:
                yield ExtractBatch(table=table, columns=columns, rows=batch, cursor_value="")
        except ConnectorError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _map_exception(exc) from exc
        finally:
            try:
                client.close()
            except Exception:  # noqa: BLE001
                pass

    def extract_incremental(
        self, table: str, cursor: dict[str, Any], batch_size: int
    ) -> Iterator[ExtractBatch]:
        size = min(int(batch_size), self.max_batch_rows)
        columns = self.discover_schema(table)
        col_names = {c.name for c in columns}
        cursor = cursor or {}
        cursor_key = cursor.get("cursor_key") or self.cursor_keys()[0]
        if col_names and cursor_key not in col_names:
            raise ConnectorError("E_CONFIG_INVALID", f"游标字段不存在: {cursor_key}")
        last_value = cursor.get("cursor_value") or ""
        client = self._client()
        try:
            coll = client[self._database][table]
            sample = coll.find_one({cursor_key: {"$exists": True}})
            kind = _field_kind(sample.get(cursor_key)) if sample else "str"
            query: dict[str, Any] = {}
            if last_value != "":
                query = {cursor_key: {"$gt": _coerce_cursor(kind, last_value)}}
            batch: list[dict[str, Any]] = []
            last_cursor = last_value
            for doc in coll.find(query).sort(cursor_key, 1).batch_size(size):
                batch.append({k: _norm_mongo(v) for k, v in doc.items()})
                last_cursor = _cursor_str(doc.get(cursor_key))
                if len(batch) >= size:
                    yield ExtractBatch(
                        table=table, columns=columns, rows=batch, cursor_value=last_cursor
                    )
                    batch = []
            if batch:
                yield ExtractBatch(
                    table=table, columns=columns, rows=batch, cursor_value=last_cursor
                )
        except ConnectorError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _map_exception(exc) from exc
        finally:
            try:
                client.close()
            except Exception:  # noqa: BLE001
                pass
