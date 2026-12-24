"""S3 / S3 兼容对象存储连接器：对象=表，支持 CSV / JSON / JSONL（full）。"""
from __future__ import annotations

import csv
import io
import json
import tempfile
import time
from contextlib import contextmanager
from typing import Any, Iterator

from app.config import settings
from app.connector.base import BaseConnector, ColumnSpec, ConnectorError, ExtractBatch
from app.connector.registry import register
from app.connector.typemap import coerce_by_hint, hint_to_clickhouse, normalize_value


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def _infer_type(value: Any) -> str:
    if isinstance(value, bool):
        return "Bool"
    if isinstance(value, int):
        return "Int64"
    if isinstance(value, float):
        return "Float64"
    return "String"


def _map_exception(exc: Exception) -> ConnectorError:
    msg = str(exc)
    lowered = msg.lower()
    if "signature" in lowered or "access denied" in lowered or "invalidaccesskeyid" in lowered or "forbidden" in lowered:
        return ConnectorError("E_AUTH_FAILED", f"对象存储鉴权失败: {msg}")
    if "no such key" in lowered or "nosuchkey" in lowered or "not found" in lowered:
        return ConnectorError("E_TABLE_NOT_FOUND", f"对象不存在: {msg}")
    if "no such bucket" in lowered or "nosuchbucket" in lowered:
        return ConnectorError("E_TABLE_NOT_FOUND", f"Bucket 不存在: {msg}")
    return ConnectorError("E_CONN_REFUSED", f"对象存储错误: {msg}", retryable=True)


@register
class S3Connector(BaseConnector):
    type_key = "s3"
    supported_modes = ("full",)
    description = "S3 / S3 兼容对象存储（CSV / JSON / JSONL）"
    max_batch_rows = 50000

    @property
    def _bucket(self) -> str:
        return str(self.config.get("bucket") or settings.MINIO_BUCKET_LAKE)

    @property
    def _prefix(self) -> str:
        return str(self.config.get("prefix") or "")

    def _client(self):
        try:
            from minio import Minio
        except ImportError as exc:
            raise ConnectorError("E_CONFIG_INVALID", "未安装 minio 依赖") from exc
        cfg = self.config
        endpoint = str(cfg.get("endpoint") or settings.MINIO_ENDPOINT)
        access_key = str(
            self.secret.get("access_key")
            or self.secret.get("access_key_id")
            or ""
        )
        secret_key = str(
            self.secret.get("secret_key")
            or self.secret.get("secret_access_key")
            or ""
        )
        if not access_key and endpoint == settings.MINIO_ENDPOINT:
            access_key = settings.MINIO_ACCESS_KEY
            secret_key = settings.MINIO_SECRET_KEY
        if not access_key or not secret_key:
            raise ConnectorError("E_CONFIG_INVALID", "s3 secret 缺少 access_key / secret_key")
        try:
            return Minio(
                endpoint,
                access_key=access_key,
                secret_key=secret_key,
                secure=_as_bool(cfg.get("secure", settings.MINIO_SECURE)),
                region=cfg.get("region") or None,
            )
        except Exception as exc:  # noqa: BLE001
            raise _map_exception(exc) from exc

    def _format(self, object_key: str) -> str:
        fmt = str(self.config.get("format") or "").strip().lower()
        if fmt:
            if fmt in ("ndjson", "jsonl"):
                return "jsonl"
            if fmt in ("json", "csv"):
                return fmt
            raise ConnectorError("E_CONFIG_INVALID", f"不支持的对象格式: {fmt}")
        lowered = object_key.lower()
        if lowered.endswith((".jsonl", ".ndjson")):
            return "jsonl"
        if lowered.endswith(".json"):
            return "json"
        return "csv"

    @contextmanager
    def _open_object(self, object_key: str):
        client = self._client()
        resp = None
        spool = tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024)
        try:
            try:
                resp = client.get_object(self._bucket, object_key)
            except Exception as exc:  # noqa: BLE001
                raise _map_exception(exc) from exc
            try:
                # MinIO 的 HTTPResponse 直接交给 TextIOWrapper 会在首行后关闭，先按块落缓冲
                for chunk in resp.stream(1024 * 1024):
                    if chunk:
                        spool.write(chunk)
            except Exception as exc:  # noqa: BLE001
                raise _map_exception(exc) from exc
            spool.seek(0)
            encoding = self.config.get("encoding") or "utf-8-sig"
            text = io.TextIOWrapper(spool, encoding=encoding, newline="")
            try:
                yield text
            finally:
                try:
                    text.close()
                except Exception:  # noqa: BLE001
                    pass
        finally:
            try:
                spool.close()
            except Exception:  # noqa: BLE001
                pass
            if resp is not None:
                try:
                    resp.close()
                    resp.release_conn()
                except Exception:  # noqa: BLE001
                    pass

    def _csv_columns(self, headers: list[str]) -> list[ColumnSpec]:
        header_map = self.config.get("header_map") or {}
        hints = self.config.get("type_hints") or {}
        specs: list[ColumnSpec] = []
        for original in headers:
            name = header_map.get(original, original)
            hint = hints.get(name, hints.get(original))
            target = hint_to_clickhouse(hint) if hint else "String"
            specs.append(
                ColumnSpec(
                    name=name,
                    source_type=hint or "string",
                    target_type=target,
                    nullable=True,
                )
            )
        return specs

    def _csv_reader(self, text) -> csv.reader:
        return csv.reader(
            text,
            delimiter=self.config.get("delimiter") or ",",
            quotechar=self.config.get("quotechar") or '"',
        )

    def _json_rows(self, text, fmt: str) -> Iterator[dict[str, Any]]:
        if fmt == "jsonl":
            for line in text:
                line = line.strip()
                if not line:
                    continue
                item = json.loads(line)
                if isinstance(item, dict):
                    yield {k: normalize_value(v) for k, v in item.items()}
            return
        payload = json.load(text)
        if isinstance(payload, dict):
            items = [payload]
        elif isinstance(payload, list):
            items = payload
        else:
            items = []
        for item in items:
            if isinstance(item, dict):
                yield {k: normalize_value(v) for k, v in item.items()}

    def test_connection(self) -> dict[str, Any]:
        started = time.perf_counter()
        client = self._client()
        try:
            exists = client.bucket_exists(self._bucket)
            if not exists:
                raise ConnectorError("E_TABLE_NOT_FOUND", f"Bucket 不存在: {self._bucket}")
            objects = client.list_objects(self._bucket, prefix=self._prefix, recursive=True)
            first = next(iter(objects), None)
            message = "连接成功"
            if first is not None:
                message = f"连接成功，示例对象={first.object_name}"
        except ConnectorError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _map_exception(exc) from exc
        return {
            "ok": True,
            "latency_ms": int((time.perf_counter() - started) * 1000),
            "message": message,
            "server_version": self.type_key,
        }

    def discover_schema(self, table: str | None = None) -> list[ColumnSpec]:
        client = self._client()
        try:
            if table is None:
                objects = client.list_objects(self._bucket, prefix=self._prefix, recursive=True)
                result: list[ColumnSpec] = []
                for obj in objects:
                    if obj.object_name.endswith("/"):
                        continue
                    result.append(
                        ColumnSpec(
                            name=obj.object_name,
                            source_type="object",
                            target_type="String",
                            nullable=False,
                        )
                    )
                return result
        except ConnectorError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _map_exception(exc) from exc

        fmt = self._format(table)
        try:
            with self._open_object(table) as text:
                if fmt == "csv":
                    reader = self._csv_reader(text)
                    first = next(reader, None)
                    if first is None:
                        raise ConnectorError("E_CONFIG_INVALID", "CSV 对象为空")
                    if self.config.get("has_header", True):
                        headers = [h.strip() for h in first]
                    else:
                        headers = [f"col_{i + 1}" for i in range(len(first))]
                    return self._csv_columns(headers)
                row = next(self._json_rows(text, fmt), None)
                if row is None:
                    return []
                candidates = set(self.cursor_keys())
                specs: list[ColumnSpec] = []
                for key, value in row.items():
                    target = _infer_type(value)
                    specs.append(
                        ColumnSpec(
                            name=key,
                            source_type=type(value).__name__,
                            target_type=target,
                            nullable=key not in candidates,
                            is_cursor=False,
                        )
                    )
                return specs
        except ConnectorError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _map_exception(exc) from exc

    def extract_full(self, table: str, batch_size: int) -> Iterator[ExtractBatch]:
        size = min(int(batch_size), self.max_batch_rows)
        columns = self.discover_schema(table)
        fmt = self._format(table)
        try:
            with self._open_object(table) as text:
                batch: list[dict[str, Any]] = []
                if fmt == "csv":
                    header_map = self.config.get("header_map") or {}
                    hints = self.config.get("type_hints") or {}
                    has_header = self.config.get("has_header", True)
                    reader = self._csv_reader(text)
                    first = next(reader, None)
                    if first is None:
                        return
                    if has_header:
                        headers = [h.strip() for h in first]
                        data_rows = reader
                    else:
                        headers = [f"col_{i + 1}" for i in range(len(first))]
                        data_rows = iter([first, *reader])
                    mapped = [header_map.get(h, h) for h in headers]
                    for values in data_rows:
                        row: dict[str, Any] = {}
                        for idx, name in enumerate(mapped):
                            original = headers[idx]
                            hint = hints.get(name, hints.get(original))
                            raw = values[idx] if idx < len(values) else None
                            row[name] = coerce_by_hint(raw, hint)
                        batch.append(row)
                        if len(batch) >= size:
                            yield ExtractBatch(
                                table=table, columns=columns, rows=batch, cursor_value=""
                            )
                            batch = []
                else:
                    for row in self._json_rows(text, fmt):
                        batch.append(row)
                        if len(batch) >= size:
                            yield ExtractBatch(
                                table=table, columns=columns, rows=batch, cursor_value=""
                            )
                            batch = []
                if batch:
                    yield ExtractBatch(table=table, columns=columns, rows=batch, cursor_value="")
        except ConnectorError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _map_exception(exc) from exc
