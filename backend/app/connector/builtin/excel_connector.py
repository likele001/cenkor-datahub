"""Excel 连接器：本地 DATA_DIR 路径或 MinIO 对象，openpyxl 只读流式读取。"""
from __future__ import annotations

import io
import time
from typing import Any, Iterator

from app.config import settings
from app.connector.base import BaseConnector, ColumnSpec, ConnectorError, ExtractBatch
from app.connector.builtin.csv_connector import resolve_data_path
from app.connector.registry import register
from app.connector.typemap import coerce_by_hint, hint_to_clickhouse


@register
class ExcelConnector(BaseConnector):
    type_key = "excel"
    supported_modes = ("full",)
    description = "Excel 工作簿（xlsx，本地路径或 MinIO 对象）"

    def _load_workbook(self):
        try:
            from openpyxl import load_workbook
        except ImportError as exc:
            raise ConnectorError("E_CONFIG_INVALID", "未安装 openpyxl 依赖") from exc
        cfg = self.config
        try:
            if cfg.get("path"):
                p = resolve_data_path(cfg["path"])
                if not p.is_file():
                    raise ConnectorError("E_CONFIG_INVALID", f"Excel 文件不存在: {cfg['path']}")
                return load_workbook(filename=str(p), read_only=True, data_only=True)
            if cfg.get("object_key"):
                from minio import Minio

                client = Minio(
                    settings.MINIO_ENDPOINT,
                    access_key=settings.MINIO_ACCESS_KEY,
                    secret_key=settings.MINIO_SECRET_KEY,
                    secure=settings.MINIO_SECURE,
                )
                bucket = cfg.get("bucket") or settings.MINIO_BUCKET_LAKE
                resp = client.get_object(bucket, cfg["object_key"])
                try:
                    data = resp.read()
                finally:
                    resp.close()
                    resp.release_conn()
                return load_workbook(filename=io.BytesIO(data), read_only=True, data_only=True)
        except ConnectorError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise ConnectorError("E_CONFIG_INVALID", f"Excel 读取失败: {exc}") from exc
        raise ConnectorError("E_CONFIG_INVALID", "excel 需要 path 或 object_key")

    def _sheet(self, wb):
        name = self.config.get("sheet_name")
        if name:
            if name not in wb.sheetnames:
                raise ConnectorError("E_CONFIG_INVALID", f"工作表不存在: {name}")
            return wb[name]
        return wb.worksheets[0] if wb.worksheets else None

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

    def test_connection(self) -> dict[str, Any]:
        started = time.perf_counter()
        wb = self._load_workbook()
        try:
            ws = self._sheet(wb)
            if ws is None:
                raise ConnectorError("E_CONFIG_INVALID", "工作簿没有工作表")
            first = next(ws.iter_rows(min_row=1, max_row=1, values_only=True), None)
            sheets = ",".join(wb.sheetnames)
        finally:
            wb.close()
        return {
            "ok": True,
            "latency_ms": int((time.perf_counter() - started) * 1000),
            "message": f"可读，工作表={sheets}，首行列数={len(first or ())}",
            "server_version": "excel",
        }

    def discover_schema(self, table: str | None = None) -> list[ColumnSpec]:
        wb = self._load_workbook()
        try:
            ws = self._sheet(wb)
            if ws is None:
                raise ConnectorError("E_CONFIG_INVALID", "工作簿没有工作表")
            header_row = int(self.config.get("header_row", 1))
            row = next(ws.iter_rows(min_row=header_row, max_row=header_row, values_only=True), None)
            if row is None:
                raise ConnectorError("E_CONFIG_INVALID", "表头行为空")
            headers = [str(v).strip() if v is not None else f"col_{i + 1}" for i, v in enumerate(row)]
            return self._columns(headers)
        finally:
            wb.close()

    def extract_full(self, table: str, batch_size: int) -> Iterator[ExtractBatch]:
        size = min(int(batch_size), self.max_batch_rows)
        header_map = self.config.get("header_map") or {}
        hints = self.config.get("type_hints") or {}
        header_row = int(self.config.get("header_row", 1))
        wb = self._load_workbook()
        try:
            ws = self._sheet(wb)
            if ws is None:
                raise ConnectorError("E_CONFIG_INVALID", "工作簿没有工作表")
            rows_iter = ws.iter_rows(values_only=True)
            headers: list[str] = []
            columns: list[ColumnSpec] = []
            mapped: list[str] = []
            batch: list[dict[str, Any]] = []
            for idx, values in enumerate(rows_iter, start=1):
                if idx < header_row:
                    continue
                if idx == header_row:
                    headers = [
                        str(v).strip() if v is not None else f"col_{i + 1}"
                        for i, v in enumerate(values)
                    ]
                    columns = self._columns(headers)
                    mapped = [header_map.get(h, h) for h in headers]
                    continue
                if values is None:
                    continue
                row: dict[str, Any] = {}
                for i, name in enumerate(mapped):
                    original = headers[i]
                    hint = hints.get(name, hints.get(original))
                    raw = values[i] if i < len(values) else None
                    row[name] = coerce_by_hint(raw, hint)
                batch.append(row)
                if len(batch) >= size:
                    yield ExtractBatch(table=table, columns=columns, rows=batch, cursor_value="")
                    batch = []
            if batch:
                yield ExtractBatch(table=table, columns=columns, rows=batch, cursor_value="")
        finally:
            wb.close()
