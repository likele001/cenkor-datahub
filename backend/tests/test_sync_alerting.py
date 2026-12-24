"""同步引擎终态落库与告警静默窗/消息逻辑。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.core.alerting import _message_failure, _parse_bool, _silence_due
from app.models.sync import SyncAlert, SyncRun
from app.worker.engine import RunResult, SyncEngine


class _FakeJob:
    def __init__(self):
        self.key = "orders_sync"
        self.name = "订单同步"
        self.last_run_at = None
        self.last_status = "never"
        self.updated_at = None


class _FakeRun:
    def __init__(self):
        self.id = 11
        self.trace_id = "trace"
        self.status = "running"
        self.finished_at = None
        self.rows_read = 0
        self.rows_written = 0
        self.error_msg = ""


class _FakeDb:
    def __init__(self):
        self.committed = 0

    def commit(self):
        self.committed += 1


def test_run_result_to_dict():
    result = RunResult(3, "orders_sync", "failed", 10, 0, "boom")
    data = result.to_dict()
    assert data == {
        "run_id": 3,
        "job_key": "orders_sync",
        "status": "failed",
        "rows_read": 10,
        "rows_written": 0,
        "error_msg": "boom",
    }


def test_finalize_marks_partial_as_failed_on_job():
    db = _FakeDb()
    job = _FakeJob()
    run = _FakeRun()
    SyncEngine._finalize(db, run, job, "partial", 100, 40, "E_SINK_WRITE_FAILED: disk full")
    assert run.status == "partial"
    assert run.rows_read == 100
    assert run.rows_written == 40
    assert run.finished_at is not None
    assert job.last_status == "failed"
    assert job.last_run_at is not None
    assert db.committed == 1


def test_finalize_success_truncates_error_and_sets_status():
    db = _FakeDb()
    job = _FakeJob()
    run = _FakeRun()
    SyncEngine._finalize(db, run, job, "success", 5, 5, "")
    assert run.status == "success"
    assert job.last_status == "success"
    assert run.error_msg == ""


def test_parse_bool_variants():
    assert _parse_bool(None, True) is True
    assert _parse_bool(False, True) is False
    assert _parse_bool("false", True) is False
    assert _parse_bool("1", False) is True
    assert _parse_bool("on", False) is True
    assert _parse_bool("unknown", True) is True


def test_silence_window_logic():
    now = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)
    alert = SyncAlert(notified_at=now - timedelta(minutes=5))
    assert _silence_due(alert, now, 30) is False
    assert _silence_due(alert, now, 5) is True
    assert _silence_due(alert, now, 0) is True
    alert.notified_at = None
    assert _silence_due(alert, now, 30) is True


def test_failure_message_contains_job_and_error():
    job = _FakeJob()
    run = _FakeRun()
    msg = _message_failure(job, "failed", run, "E_UNKNOWN_CONNECTOR: x")
    assert "orders_sync" in msg
    assert "run_id=11" in msg
    assert "E_UNKNOWN_CONNECTOR" in msg
