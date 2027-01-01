"""REST API 连接器：page / offset / cursor 三种分页，支持全量与增量。"""
from __future__ import annotations

import json
import time
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Iterator

import httpx

from app.connector.base import BaseConnector, ColumnSpec, ConnectorError, ExtractBatch
from app.connector.registry import register
from app.connector.typemap import coerce_by_hint, infer_clickhouse_type, normalize_value


def _dig(payload: Any, path: str | None) -> Any:
    if not path:
        return payload
    cur = payload
    for part in path.split("."):
        if isinstance(cur, dict):
            cur = cur.get(part)
        elif isinstance(cur, list) and part.isdigit():
            idx = int(part)
            cur = cur[idx] if idx < len(cur) else None
        else:
            return None
        if cur is None:
            return None
    return cur


@register
class RestApiConnector(BaseConnector):
    type_key = "rest_api"
    supported_modes = ("full", "incremental")
    description = "REST API 拉取（page/offset/cursor 分页，Bearer/API Key/Basic 鉴权）"

    def _validate(self) -> None:
        cfg = self.config
        if not cfg.get("base_url"):
            raise ConnectorError("E_CONFIG_INVALID", "rest_api config 缺少 base_url")
        if not cfg.get("resource"):
            raise ConnectorError("E_CONFIG_INVALID", "rest_api config 缺少 resource")

    def _url(self) -> str:
        return str(self.config["base_url"]).rstrip("/") + "/" + str(self.config["resource"]).lstrip("/")

    def _auth(self) -> tuple[dict[str, str], Any]:
        auth_type = (self.config.get("auth_type") or "none").lower()
        headers: dict[str, str] = {}
        auth: Any = None
        if auth_type == "bearer":
            token = self.secret.get("token")
            if not token:
                raise ConnectorError("E_CONFIG_INVALID", "auth_type=bearer 需要 secret.token")
            headers["Authorization"] = f"Bearer {token}"
        elif auth_type == "api_key":
            key = self.secret.get("api_key")
            if not key:
                raise ConnectorError("E_CONFIG_INVALID", "auth_type=api_key 需要 secret.api_key")
            headers[self.config.get("api_key_header", "X-API-Key")] = key
        elif auth_type == "basic":
            basic = self.secret.get("basic") or {}
            if not basic.get("user"):
                raise ConnectorError("E_CONFIG_INVALID", "auth_type=basic 需要 secret.basic.user")
            auth = (basic.get("user", ""), basic.get("password", ""))
        elif auth_type not in ("none", ""):
            raise ConnectorError("E_CONFIG_INVALID", f"不支持的 auth_type: {auth_type}")
        return headers, auth

    def _client(self) -> httpx.Client:
        headers, auth = self._auth()
        # 多请求头凭据（如 X-App-Key + X-App-Secret）：secret.headers 与 config.headers 合并
        secret_headers = self.secret.get("headers") or {}
        if isinstance(secret_headers, str):
            try:
                secret_headers = json.loads(secret_headers)
            except ValueError:
                secret_headers = {}
        if isinstance(secret_headers, dict):
            headers.update({str(k): str(v) for k, v in secret_headers.items()})
        extra_headers = self.config.get("headers") or {}
        if isinstance(extra_headers, dict):
            headers.update({str(k): str(v) for k, v in extra_headers.items()})
        return httpx.Client(
            headers=headers,
            auth=auth,
            timeout=float(self.config.get("timeout_seconds", 30)),
            follow_redirects=True,
        )

    def _request(self, client: httpx.Client, params: dict[str, Any]) -> Any:
        """发请求并处理 429 退避与错误码映射。"""
        method = (self.config.get("method") or "GET").upper()
        url = self._url()
        last_error: ConnectorError | None = None
        for attempt in range(3):
            try:
                resp = client.request(method, url, params=params)
            except httpx.TimeoutException as exc:
                raise ConnectorError("E_CONN_REFUSED", f"请求超时: {exc}", retryable=True) from exc
            except httpx.HTTPError as exc:
                raise ConnectorError("E_CONN_REFUSED", f"请求失败: {exc}", retryable=True) from exc
            if resp.status_code in (401, 403):
                raise ConnectorError("E_AUTH_FAILED", f"REST API 鉴权失败: HTTP {resp.status_code}")
            if resp.status_code == 404:
                raise ConnectorError("E_TABLE_NOT_FOUND", f"REST API 资源不存在: {url}")
            if resp.status_code == 429:
                retry_after = resp.headers.get("Retry-After")
                delay = 2.0 ** attempt
                if retry_after:
                    try:
                        delay = min(float(retry_after), 30.0)
                    except ValueError:
                        pass
                last_error = ConnectorError("E_RATE_LIMITED", "REST API 触发限流 429", retryable=True)
                if attempt < 2:
                    time.sleep(delay)
                    continue
                raise last_error
            if resp.status_code >= 500:
                last_error = ConnectorError(
                    "E_CONN_REFUSED", f"REST API 服务端错误: HTTP {resp.status_code}", retryable=True
                )
                if attempt < 2:
                    time.sleep(2.0 ** attempt)
                    continue
                raise last_error
            if resp.status_code >= 400:
                raise ConnectorError("E_CONFIG_INVALID", f"REST API 返回 HTTP {resp.status_code}: {resp.text[:200]}")
            try:
                return resp.json()
            except ValueError as exc:
                raise ConnectorError("E_CONFIG_INVALID", "REST API 返回非 JSON 内容") from exc
        raise last_error or ConnectorError("E_CONN_REFUSED", "REST API 请求失败", retryable=True)

    def _records(self, payload: Any) -> list[dict[str, Any]]:
        data = _dig(payload, self.config.get("record_path"))
        if data is None:
            return []
        if isinstance(data, dict):
            return [data]
        if isinstance(data, list):
            return [r for r in data if isinstance(r, dict)]
        return []

    def test_connection(self) -> dict[str, Any]:
        self._validate()
        started = time.perf_counter()
        params: dict[str, Any] = {}
        pagination = self.config.get("pagination") or {}
        if pagination.get("type") in ("page", "offset", "cursor"):
            size_param = pagination.get("size_param") or "size"
            params[size_param] = 1
        with self._client() as client:
            payload = self._request(client, params)
        records = self._records(payload)
        return {
            "ok": True,
            "latency_ms": int((time.perf_counter() - started) * 1000),
            "message": f"请求成功，样本记录 {len(records)} 条",
            "server_version": "rest_api",
        }

    def _cursor_field(self) -> str:
        """增量游标字段（config.incremental.cursor_field），空表示沿用分页游标。"""
        inc = self.config.get("incremental") or {}
        if isinstance(inc, dict):
            return str(inc.get("cursor_field") or "")
        return ""

    @staticmethod
    def _fmt_cursor(value: Any) -> str:
        """游标值统一成字符串：时间按 YYYY-MM-DD HH:MM:SS，其他直接 str。"""
        if isinstance(value, datetime):
            return value.strftime("%Y-%m-%d %H:%M:%S")
        if isinstance(value, date):
            return value.strftime("%Y-%m-%d")
        return str(value)

    def _hints(self) -> dict[str, str]:
        """按列强制类型（config.type_hints = {"updated_at": "datetime"}）。"""
        hints = self.config.get("type_hints") or {}
        if not isinstance(hints, dict):
            return {}
        return {str(k): str(v) for k, v in hints.items()}

    @staticmethod
    def _hint_type(hint: str) -> str:
        h = (hint or "").strip().lower()
        fixed = {
            "int": "Int64",
            "integer": "Int64",
            "bigint": "Int64",
            "float": "Float64",
            "double": "Float64",
            "bool": "Bool",
            "boolean": "Bool",
            "datetime": "DateTime",
            "date": "Date",
            "string": "String",
            "str": "String",
        }
        if h in fixed:
            return fixed[h]
        if h.startswith("decimal"):
            return "Decimal(18,4)"
        raise ConnectorError("E_TYPE_UNSUPPORTED", f"不支持的 type_hints: {hint}")

    @classmethod
    def _widen(cls, values: list[Any]) -> str:
        """多行采样推断：同类取该类，数值混用取 Float64，跨族退回 String。"""
        kinds: set[str] = set()
        for v in values:
            if v is None:
                continue
            if isinstance(v, bool):
                kinds.add("Bool")
            elif isinstance(v, int):
                kinds.add("Int64")
            elif isinstance(v, float):
                kinds.add("Float64")
            elif isinstance(v, Decimal):
                kinds.add("Decimal(18,4)")
            elif isinstance(v, datetime):
                kinds.add("DateTime")
            elif isinstance(v, date):
                kinds.add("Date")
            elif isinstance(v, str):
                kinds.add("String")
            else:
                return "String"
        if not kinds:
            return "String"
        if kinds <= {"Int64", "Float64"}:
            return "Int64" if kinds == {"Int64"} else "Float64"
        if len(kinds) == 1:
            return next(iter(kinds))
        return "String"

    def discover_schema(self, table: str | None = None) -> list[ColumnSpec]:
        self._validate()
        pagination = self.config.get("pagination") or {}
        params: dict[str, Any] = {}
        if pagination.get("type") in ("page", "offset", "cursor"):
            size_param = pagination.get("size_param") or "size"
            params[size_param] = int(pagination.get("sample_size") or 50)
        with self._client() as client:
            payload = self._request(client, params)
        records = self._records(payload)
        field_mapping = self.config.get("field_mapping") or {}
        return [replace(c, name=field_mapping.get(c.name, c.name)) for c in self._columns_from_records(records)]

    def _iter_pages(
        self, batch_size: int, extra_params: dict[str, Any]
    ) -> Iterator[tuple[list[dict[str, Any]], dict[str, Any]]]:
        """按分页策略逐页产出 (records, meta)。"""
        cfg = self.config
        pagination = cfg.get("pagination") or {}
        ptype = pagination.get("type") or "none"
        size = int(pagination.get("size") or min(batch_size, 1000))
        size_param = pagination.get("size_param") or "size"
        field_mapping = cfg.get("field_mapping") or {}
        total_path = cfg.get("total_path")
        qps = float(cfg.get("rate_limit_qps") or 0)
        interval = (1.0 / qps) if qps > 0 else 0.0
        last_request = 0.0

        def _throttle() -> None:
            nonlocal last_request
            if interval > 0:
                wait = interval - (time.monotonic() - last_request)
                if wait > 0:
                    time.sleep(wait)
                last_request = time.monotonic()

        with self._client() as client:
            if ptype == "page":
                page_param = pagination.get("page_param") or "page"
                page = int(pagination.get("start", 1))
                fetched = 0
                while True:
                    params = {**extra_params, page_param: page, size_param: size}
                    _throttle()
                    payload = self._request(client, params)
                    records = self._records(payload)
                    if not records:
                        break
                    mapped = [self._map_row(r, field_mapping) for r in records]
                    yield mapped, {"page": page}
                    fetched += len(records)
                    total = _dig(payload, total_path) if total_path else None
                    if total is not None:
                        try:
                            if fetched >= int(total):
                                break
                        except (TypeError, ValueError):
                            pass
                    if len(records) < size:
                        break
                    page += 1
            elif ptype == "offset":
                offset_param = pagination.get("offset_param") or "offset"
                offset = int(pagination.get("start", 0))
                while True:
                    params = {**extra_params, offset_param: offset, size_param: size}
                    _throttle()
                    payload = self._request(client, params)
                    records = self._records(payload)
                    if not records:
                        break
                    mapped = [self._map_row(r, field_mapping) for r in records]
                    yield mapped, {"offset": offset + len(records)}
                    if len(records) < size:
                        break
                    offset += size
            elif ptype == "cursor":
                cursor_param = pagination.get("cursor_param") or "cursor"
                cursor_path = pagination.get("cursor_path") or "next_cursor"
                token: str | None = None
                while True:
                    params = {**extra_params, size_param: size}
                    if token:
                        params[cursor_param] = token
                    _throttle()
                    payload = self._request(client, params)
                    records = self._records(payload)
                    if not records:
                        break
                    mapped = [self._map_row(r, field_mapping) for r in records]
                    next_token = _dig(payload, cursor_path)
                    yield mapped, {"next": next_token}
                    if not next_token or len(records) < size:
                        break
                    token = str(next_token)
            else:
                _throttle()
                payload = self._request(client, dict(extra_params))
                records = self._records(payload)
                if records:
                    yield [self._map_row(r, field_mapping) for r in records], {}

    def _map_row(self, row: dict[str, Any], field_mapping: dict[str, str]) -> dict[str, Any]:
        hints = self._hints()
        mapped: dict[str, Any] = {}
        for key, value in row.items():
            if key in hints:
                mapped[field_mapping.get(key, key)] = coerce_by_hint(value, hints[key])
            else:
                mapped[field_mapping.get(key, key)] = normalize_value(value)
        return mapped

    def _batches(
        self, table: str, batch_size: int, extra_params: dict[str, Any]
    ) -> Iterator[ExtractBatch]:
        self._validate()
        size = min(int(batch_size), self.max_batch_rows)
        columns: list[ColumnSpec] | None = None
        field_mapping = self.config.get("field_mapping") or {}
        cursor_field = self._cursor_field()
        cursor_key = field_mapping.get(cursor_field, cursor_field) if cursor_field else ""
        for records, meta in self._iter_pages(size, extra_params):
            if columns is None:
                columns = self._columns_from_records(records)
            for i in range(0, len(records), size):
                chunk = records[i : i + size]
                cursor_value = ""
                if cursor_key:
                    values = [r.get(cursor_key) for r in chunk]
                    values = [v for v in values if v is not None]
                    if values:
                        try:
                            cursor_value = self._fmt_cursor(max(values))
                        except TypeError:
                            cursor_value = ""
                if not cursor_value:
                    # 未配 cursor_field 时退回分页游标（老行为，兼容已有任务）
                    cursor_value = str(meta.get("next") or meta.get("page") or meta.get("offset") or "")
                yield ExtractBatch(
                    table=table,
                    columns=columns,
                    rows=chunk,
                    cursor_value=cursor_value,
                    meta=meta,
                )

    def _columns_from_records(self, records: list[dict[str, Any]]) -> list[ColumnSpec]:
        """按前 50 行联合推断列类型（首行为空不再一律判成字符串）。"""
        if not records:
            return []
        hints = self._hints()
        cursor_field = self._cursor_field()
        sample = records[:50]
        names: list[str] = []
        for record in sample:
            for key in record:
                if key not in names:
                    names.append(key)
        specs: list[ColumnSpec] = []
        for name in names:
            values = [record.get(name) for record in sample]
            non_null = [v for v in values if v is not None]
            hint = hints.get(name)
            if hint:
                target = self._hint_type(hint)
                nullable = len(non_null) != len(values)
            else:
                target = self._widen(non_null) if non_null else "String"
                nullable = len(non_null) != len(values)
                if target == "String" and non_null and not all(isinstance(v, str) for v in non_null):
                    nullable = True
            specs.append(
                ColumnSpec(
                    name=name,
                    source_type=type(non_null[0]).__name__ if non_null else "NoneType",
                    target_type=target,
                    nullable=nullable,
                    is_cursor=bool(cursor_field) and name == cursor_field,
                )
            )
        return specs

    def extract_full(self, table: str, batch_size: int) -> Iterator[ExtractBatch]:
        yield from self._batches(table, batch_size, {})

    def extract_incremental(
        self, table: str, cursor: dict[str, Any], batch_size: int
    ) -> Iterator[ExtractBatch]:
        self._validate()
        cfg_inc = self.config.get("incremental") or {}
        param = cfg_inc.get("param")
        if not param:
            raise ConnectorError("E_UNSUPPORTED_MODE", "rest_api 未配置 incremental.param")
        extra: dict[str, Any] = {}
        cursor = cursor or {}
        value = cursor.get("cursor_value") or ""
        if value:
            extra[param] = value
        yield from self._batches(table, batch_size, extra)
