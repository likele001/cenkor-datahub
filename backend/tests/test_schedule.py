"""调度增强（C-05）：重试退避、补数日期、DAG 环检测、超时中止与终态。"""
from __future__ import annotations

from datetime import date

import pytest

from app.worker.engine import RunResult, SyncEngine, _dep_skip_reason, _to_date
from app.worker.schedule import (
    backfill_dates,
    has_dependency_cycle,
    parse_iso_date,
    resolve_retry_delays,
)


def test_resolve_retry_delays_exponential():
    assert resolve_retry_delays(3, 5) == (5.0, 10.0, 20.0)
    assert resolve_retry_delays(0, 5) == ()
    assert resolve_retry_delays(-1, 5) == ()
    assert resolve_retry_delays(2, 0) == (0.0, 0.0)


def test_resolve_retry_delays_capped():
    delays = resolve_retry_delays(10, 100, cap=300.0)
    assert delays == (100.0, 200.0, 300.0, 300.0, 300.0, 300.0, 300.0, 300.0, 300.0, 300.0)


def test_parse_iso_date():
    assert parse_iso_date("2026-12-23") == date(2026, 12, 23)
    assert parse_iso_date(" 2026-01-01 ") == date(2026, 1, 1)
    assert parse_iso_date("2026/12/23") is None
    assert parse_iso_date("") is None
    assert parse_iso_date(None) is None


def test_backfill_dates_daily_range():
    days = backfill_dates(date(2026, 12, 1), date(2026, 12, 3))
    assert [d.isoformat() for d in days] == ["2026-12-01", "2026-12-02", "2026-12-03"]
    assert backfill_dates(date(2026, 12, 1), date(2026, 12, 1)) == [date(2026, 12, 1)]
    with pytest.raises(ValueError):
        backfill_dates(date(2026, 12, 3), date(2026, 12, 1))
    with pytest.raises(ValueError):
        backfill_dates(date(2026, 1, 1), date(2026, 12, 31), max_days=30)


def test_has_dependency_cycle():
    assert has_dependency_cycle({1: set(), 2: {1}}) is False
    assert has_dependency_cycle({1: {2}, 2: {1}}) is True
    assert has_dependency_cycle({1: {2}, 2: {3}, 3: {1}}) is True
    # 菱形依赖不是环
    assert has_dependency_cycle({2: {1}, 3: {1}, 4: {2, 3}}) is False


def test_to_date_handles_none_str_and_date():
    assert _to_date(None) is None
    assert _to_date("") is None
    assert _to_date("2026-12-23") == date(2026, 12, 23)
    assert _to_date("2026-12-23T10:00:00") == date(2026, 12, 23)
    assert _to_date(date(2026, 12, 23)) == date(2026, 12, 23)
    assert _to_date("bad") is None


def test_dep_skip_reason_lists_blocking_upstreams():
    reason = _dep_skip_reason([("job_a", "failed", 12), ("job_b", "never", 0)])
    assert "job_a" in reason
    assert "run_id=12" in reason
    assert "job_b" in reason
    assert "跳过本次执行" in reason


def test_run_job_timeout_aborts_and_marks_failed(monkeypatch):
    engine = SyncEngine()
    monkeypatch.setattr(SyncEngine, "_load_timeout", staticmethod(lambda key: 1))
    called = {"inner": 0}

    def slow_inner(self, job_key, trigger_type, biz_date, abort, holder, seen):
        called["inner"] += 1
        holder["run_id"] = 9
        abort.wait(5)
        return RunResult(9, job_key, "success", 1, 1)

    marked = {}

    def fake_mark(self, job_key, holder, timeout_sec, biz_text, seen):
        marked.update({"timeout": timeout_sec, "run_id": holder.get("run_id"), "seen": seen})
        return RunResult(
            int(holder.get("run_id") or 0),
            job_key,
            "failed",
            0,
            0,
            f"E_JOB_TIMEOUT: 任务执行超过 {timeout_sec} 秒被中止",
        )

    monkeypatch.setattr(SyncEngine, "_run_job_inner", slow_inner)
    monkeypatch.setattr(SyncEngine, "_mark_timeout", fake_mark)
    result = engine.run_job("slow_job")
    assert called["inner"] == 1
    assert result.status == "failed"
    assert "E_JOB_TIMEOUT" in result.error_msg
    assert marked["timeout"] == 1
    assert marked["run_id"] == 9


def test_run_job_without_timeout_runs_inline(monkeypatch):
    engine = SyncEngine()
    monkeypatch.setattr(SyncEngine, "_load_timeout", staticmethod(lambda key: 0))

    def fast_inner(self, job_key, trigger_type, biz_date, abort, holder, seen):
        holder["run_id"] = 5
        return RunResult(5, job_key, "success", 3, 3)

    monkeypatch.setattr(SyncEngine, "_run_job_inner", fast_inner)
    result = engine.run_job("fast_job", trigger_type="manual", biz_date="2026-12-23")
    assert result.status == "success"
    assert result.rows_written == 3


def test_engine_resolves_retry_delays_from_job_or_override():
    class FakeJob:
        max_retries = 2
        retry_backoff_sec = 7

    assert SyncEngine()._resolve_retry_delays(FakeJob()) == (7.0, 14.0)
    assert SyncEngine(retry_delays=(1.0, 2.0))._resolve_retry_delays(FakeJob()) == (1.0, 2.0)


def test_finalize_cancelled_and_skipped_status():
    class FakeJob:
        key = "j"
        name = "任务"
        last_run_at = None
        last_status = "running"
        updated_at = None

    class FakeRun:
        id = 1
        trace_id = "t"
        status = "running"
        finished_at = None
        rows_read = 0
        rows_written = 0
        error_msg = ""

    class FakeDb:
        committed = 0

        def commit(self):
            self.committed += 1

    db = FakeDb()
    job = FakeJob()
    run = FakeRun()
    SyncEngine._finalize(db, run, job, "cancelled", 0, 0, "E_JOB_CANCELLED: 任务已被用户取消")
    assert run.status == "cancelled"
    assert job.last_status == "cancelled"
    job2 = FakeJob()
    run2 = FakeRun()
    SyncEngine._finalize(db, run2, job2, "skipped", 0, 0, "依赖任务未成功")
    assert job2.last_status == "skipped"
