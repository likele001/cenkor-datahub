"""连接器自检（04 篇第 10 节）：

    python -m app.connector.selftest --type mysql --config <file.json> [--secret <file.json>]

配置文件 JSON 结构：{"config": {...}, "secret": {...}, "table": "...", "mode": "full", "cursor": {...}}
输出 JSON 结果；退出码 0 = 通过。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from app.connector import registry
from app.connector.base import ConnectorError


def _load_json(path: str) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def main() -> int:
    parser = argparse.ArgumentParser(description="Connector SDK 自检")
    parser.add_argument("--type", required=True, dest="type_key")
    parser.add_argument("--config", required=True, help="JSON 配置文件（含 config/secret/table）")
    parser.add_argument("--secret", default=None, help="独立 secret JSON 文件（可选）")
    parser.add_argument("--table", default=None)
    parser.add_argument("--mode", default=None, choices=["full", "incremental", "cdc"])
    parser.add_argument("--batch-size", type=int, default=100)
    parser.add_argument("--max-batches", type=int, default=0, help="0 = 抽完所有批次")
    args = parser.parse_args()

    payload = _load_json(args.config)
    if not isinstance(payload, dict):
        payload = {}
    config = payload.get("config", payload) if "config" in payload else payload
    secret = payload.get("secret") or {}
    if args.secret:
        secret = _load_json(args.secret)
    table = args.table or payload.get("table")
    mode = args.mode or payload.get("mode") or "full"
    cursor = payload.get("cursor") or {}

    result: dict[str, Any] = {"type": args.type_key, "ok": False}
    conn = None
    try:
        cls = registry.get(args.type_key)
        result["supported_modes"] = list(cls.supported_modes)
        conn = cls(config, secret)
        result["test_connection"] = conn.test_connection()

        schema = conn.discover_schema(table)
        result["columns"] = [
            {
                "name": c.name,
                "source_type": c.source_type,
                "target_type": c.target_type,
                "nullable": c.nullable,
                "is_cursor": c.is_cursor,
            }
            for c in schema
        ]

        extract_table = table or config.get("resource") or "data"
        if mode == "full":
            gen = conn.extract_full(extract_table, args.batch_size)
        elif mode == "incremental":
            gen = conn.extract_incremental(extract_table, cursor, args.batch_size)
        else:
            gen = conn.extract_cdc(extract_table, cursor, args.batch_size)

        batches = 0
        rows = 0
        sample = None
        last_cursor = ""
        for batch in gen:
            batches += 1
            rows += len(batch.rows)
            if sample is None and batch.rows:
                sample = batch.rows[0]
            last_cursor = batch.cursor_value or last_cursor
            if args.max_batches and batches >= args.max_batches:
                break
        result["extract"] = {
            "mode": mode,
            "table": extract_table,
            "batches": batches,
            "rows": rows,
            "cursor_value": last_cursor,
            "sample": sample,
        }
        result["ok"] = True
    except ConnectorError as exc:
        result["error"] = exc.to_dict()
    except Exception as exc:  # noqa: BLE001
        result["error"] = {"code": "E_UNEXPECTED", "message": f"{type(exc).__name__}: {exc}", "retryable": False}
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass

    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
