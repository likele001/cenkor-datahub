"""MySQL 增量游标复合键分页回归：同一 updated_at 跨批同值时不丢行、不重漏。"""
from __future__ import annotations

from datetime import datetime

from app.connector.base import ColumnSpec
from app.connector.builtin.mysql import MySQLConnector


def _ts(value: datetime) -> str:
    return value.strftime("%Y-%m-%d %H:%M:%S")


class _FakeCursor:
    def __init__(self, data: list[dict]) -> None:
        self.data = sorted(data, key=lambda r: (r["updated_at"], r["id"]))
        self._out: list[dict] = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, sql: str, params: tuple) -> None:
        size = params[-1]
        if "WHERE" not in sql:
            out = self.data
        elif " OR (" in sql:
            last_value, _lv2, last_id, _size = params
            out = [
                r for r in self.data
                if _ts(r["updated_at"]) > last_value
                or (_ts(r["updated_at"]) == last_value and r["id"] > int(last_id))
            ]
        elif "WHERE `id` >" in sql:
            out = [r for r in self.data if r["id"] > int(params[0])]
        else:
            last_value = params[0]
            out = [r for r in self.data if _ts(r["updated_at"]) > last_value]
        self._out = out[:size]

    def fetchall(self) -> list[dict]:
        return self._out


class _FakeConn:
    def __init__(self, data: list[dict]) -> None:
        self.data = data

    def cursor(self, cursorclass=None):
        return _FakeCursor(self.data)

    def close(self) -> None:
        pass


def _make_connector(data: list[dict]) -> MySQLConnector:
    conn = MySQLConnector({"host": "h", "port": 3306, "database": "d"}, {"user": "u", "password": "p"})
    conn.discover_schema = lambda table: [  # type: ignore[method-assign]
        ColumnSpec("id", "int", "Int32", nullable=False),
        ColumnSpec("updated_at", "datetime", "DateTime", nullable=False, is_cursor=True),
        ColumnSpec("v", "varchar(32)", "String"),
    ]
    conn._connect = lambda cursorclass=None: _FakeConn(data)  # type: ignore[method-assign]
    return conn


def test_incremental_cursor_survives_many_identical_timestamps():
    ts0 = datetime(2026, 11, 7, 12, 0, 0)
    ts1 = datetime(2026, 11, 7, 12, 0, 1)
    # 模拟 report_units：146 行共享同一秒 updated_at，分页大小 20 会切出 7 个以上满批
    data = [{"id": i, "updated_at": ts0, "v": f"r{i}"} for i in range(1, 147)] + [
        {"id": i, "updated_at": ts1, "v": f"r{i}"} for i in range(147, 157)
    ]
    conn = _make_connector(data)

    cursor = {"cursor_key": "updated_at", "cursor_value": "", "meta_json": {}}
    got: list[int] = []
    batch_count = 0
    for batch in conn.extract_incremental("report_units", cursor, 20):
        batch_count += 1
        assert batch.meta["last_id"] is not None
        cursor["cursor_value"] = batch.cursor_value
        cursor["meta_json"] = batch.meta
        got.extend(r["id"] for r in batch.rows)

    assert batch_count == 8
    assert sorted(got) == list(range(1, 157))
    assert cursor["cursor_value"] == _ts(ts1)
    assert cursor["meta_json"]["last_id"] == 156


def test_incremental_resume_from_saved_cursor_and_last_id():
    ts0 = datetime(2026, 11, 7, 12, 0, 0)
    data = [{"id": i, "updated_at": ts0, "v": "x"} for i in range(1, 101)]
    conn = _make_connector(data)
    cursor = {
        "cursor_key": "updated_at",
        "cursor_value": _ts(ts0),
        "meta_json": {"last_id": 40},
    }
    got = [
        r["id"]
        for b in conn.extract_incremental("report_units", cursor, 30)
        for r in b.rows
    ]
    assert got == list(range(41, 101))


def test_incremental_on_id_key_uses_plain_gt():
    data = [{"id": i, "updated_at": datetime(2026, 1, 1), "v": "x"} for i in range(1, 11)]
    conn = _make_connector(data)
    cursor = {"cursor_key": "id", "cursor_value": "5", "meta_json": {}}
    got = [r["id"] for b in conn.extract_incremental("t", cursor, 3) for r in b.rows]
    assert got == [6, 7, 8, 9, 10]
