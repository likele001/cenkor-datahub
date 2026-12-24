"""CSV 连接器：本地 DATA_DIR 路径或 MinIO 对象，按字符串读入 + type_hints 强转。"""
from __future__ import annotations

import csv
import io
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from app.config import BASE_DIR, settings
from app.connector.base import BaseConnector, ColumnSpec, ConnectorError, ExtractBatch
from app.connector.registry import register
from app.connector.typemap import coerce_by_hint, hint_to_clickhouse


def resolve_data_path(raw: str) -> Path:
    """相对路径按 DATA_DIR 解析；禁止越出 DATA_DIR。"""
    data_dir = Path(settings.DATA_DIR)
    if not data_dir.is_absolute():
        data_dir = (BASE_DIR / data_dir).resolve()
    p = Path(raw)
    target = (data_dir / p).resolve() if not p.is_absolute() else p.resolve()
    try:
        target.relative_to(data_dir)
    except ValueError as exc:
        raise ConnectorError("E_CONFIG_INVALID", f"路径必须位于 DATA_DIR 内: {raw}") from exc
    return target


@register
class CsvConnector(BaseConnector):
    type_key = "csv"
    supported_modes = ("full",)
    description = "CSV 文件（DATA_DIR 本地路径或 MinIO 对象）"

    @contextmanager
    def _open_text(self):
        cfg = self.config
        encoding = cfg.get("encoding") or "utf-8-sig"
        cleanup = None
        if cfg.get("path"):
            p = resolve_data_path(cfg["path"])
            if not p.is_file():
                raise ConnectorError("E_CONFIG_INVALID", f"CSV 文件不存在: {cfg['path']}")
            raw = p.open("rb")
        elif cfg.get("object_key"):
            try:
                from minio import Minio
            except ImportError as exc:
                raise ConnectorError("E_CONFIG_INVALID", "未安装 minio 依赖") from exc
            client = Minio(
                settings.MINIO_ENDPOINT,
                access_key=settings.MINIO_ACCESS_KEY,
                secret_key=settings.MINIO_SECRET_KEY,
                secure=settings.MINIO_SECURE,
            )
            bucket = cfg.get("bucket") or settings.MINIO_BUCKET_LAKE
            try:
                resp = client.get_object(bucket, cfg["object_key"])
            except Exception as exc:  # noqa: BLE001
                raise ConnectorError("E_CONFIG_INVALID", f"MinIO 读取失败: {exc}") from exc
            raw = resp

            def cleanup() -> None:
                try:
                    resp.close()
                    resp.release_conn()
                except Exception:  # noqa: BLE001
                    pass
        else:
            raise ConnectorError("E_CONFIG_INVALID", "csv 需要 path 或 object_key")
        text = io.TextIOWrapper(raw, encoding=encoding, newline="")
        try:
            yield text
        finally:
            try:
                text.close()
            except Exception:  # noqa: BLE001
                pass
            if cleanup is not None:
                cleanup()

    def _columns(self, headers: list[str]) -> list[ColumnSpec]:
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

    def _reader(self, text) -> csv.reader:
        return csv.reader(
            text,
            delimiter=self.config.get("delimiter") or ",",
            quotechar=self.config.get("quotechar") or '"',
        )

    def test_connection(self) -> dict[str, Any]:
        started = time.perf_counter()
        try:
            with self._open_text() as text:
                reader = self._reader(text)
                first = next(reader, None)
        except ConnectorError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise ConnectorError("E_CONFIG_INVALID", f"CSV 读取失败: {exc}") from exc
        if first is None:
            raise ConnectorError("E_CONFIG_INVALID", "CSV 文件为空")
        return {
            "ok": True,
            "latency_ms": int((time.perf_counter() - started) * 1000),
            "message": f"可读，表头列数={len(first)}",
            "server_version": "csv",
        }

    def discover_schema(self, table: str | None = None) -> list[ColumnSpec]:
        with self._open_text() as text:
            reader = self._reader(text)
            first = next(reader, None)
            if first is None:
                raise ConnectorError("E_CONFIG_INVALID", "CSV 文件为空")
            has_header = self.config.get("has_header", True)
            if has_header:
                headers = [h.strip() for h in first]
            else:
                headers = [f"col_{i + 1}" for i in range(len(first))]
            return self._columns(headers)

    def extract_full(self, table: str, batch_size: int) -> Iterator[ExtractBatch]:
        size = min(int(batch_size), self.max_batch_rows)
        header_map = self.config.get("header_map") or {}
        hints = self.config.get("type_hints") or {}
        has_header = self.config.get("has_header", True)
        with self._open_text() as text:
            reader = self._reader(text)
            first = next(reader, None)
            if first is None:
                return
            if has_header:
                headers = [h.strip() for h in first]
                data_rows = reader
            else:
                headers = [f"col_{i + 1}" for i in range(len(first))]
                data_rows = iter([first, *reader])
            columns = self._columns(headers)
            mapped = [header_map.get(h, h) for h in headers]
            batch: list[dict[str, Any]] = []
            for values in data_rows:
                row: dict[str, Any] = {}
                for idx, name in enumerate(mapped):
                    original = headers[idx]
                    hint = hints.get(name, hints.get(original))
                    raw = values[idx] if idx < len(values) else None
                    row[name] = coerce_by_hint(raw, hint)
                batch.append(row)
                if len(batch) >= size:
                    yield ExtractBatch(table=table, columns=columns, rows=batch, cursor_value="")
                    batch = []
            if batch:
                yield ExtractBatch(table=table, columns=columns, rows=batch, cursor_value="")
