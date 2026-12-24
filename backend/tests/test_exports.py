"""异步导出单元测试（P1-4）：格式规范化、列级脱敏豁免、分页 SQL 构造与一次性令牌状态机（纯 mock，零外部依赖）。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.errors import ApiError
from app.models.export import ExportJob
from app.services import export_service as svc
from app.services.export_runner import (
    active_mask_fields,
    apply_masks_to_rows,
    build_page_sql,
    is_mask_exempt,
)


def _fake_mask(mask_type: str, value: Any, mask_expr: str = "") -> Any:
    if value is None:
        return None
    return f"<{mask_type}:{value}>"


def test_normalize_format_aliases_and_rejects_unknown():
    assert svc.normalize_format("csv") == "csv"
    assert svc.normalize_format("Excel") == "xlsx"
    assert svc.normalize_format("XLSX") == "xlsx"
    assert svc.normalize_format("parquet") == "parquet"
    with pytest.raises(ApiError) as ei:
        svc.normalize_format("pdf")
    assert ei.value.http_status == 422
    assert ei.value.error == "EXPORT_FORMAT_INVALID"


def test_mask_exemption_and_application_match_user_roles():
    rules = [
        ("amount_col", {"mask_type": "amount", "mask_expr": "", "role_scope": ["finance"]}),
        ("phone_col", {"mask_type": "phone", "mask_expr": "", "role_scope": []}),
    ]
    admin = SimpleNamespace(is_superuser=True, roles=["admin"])
    finance = SimpleNamespace(is_superuser=False, roles=["finance", "viewer"])
    worker = SimpleNamespace(is_superuser=False, roles=["viewer"])

    assert active_mask_fields(rules, admin) == []
    assert active_mask_fields(rules, finance) == ["phone_col"]
    assert active_mask_fields(rules, worker) == ["amount_col", "phone_col"]
    assert is_mask_exempt(rules[0][1], finance) is True
    assert is_mask_exempt(rules[0][1], worker) is False

    rows = [{"amount_col": 12345, "phone_col": "13800138000", "other": "keep"}]
    apply_masks_to_rows(rows, rules, worker, _fake_mask)
    assert rows[0] == {
        "amount_col": "<amount:12345>",
        "phone_col": "<phone:13800138000>",
        "other": "keep",
    }
    apply_masks_to_rows(rows, rules, finance, _fake_mask)
    # finance 豁免 amount，但上一轮已被改写的值不再二次处理原始值验证：用新行验证
    fresh = [{"amount_col": 12345, "phone_col": "13800138000"}]
    apply_masks_to_rows(fresh, rules, finance, _fake_mask)
    assert fresh[0]["amount_col"] == 12345
    assert fresh[0]["phone_col"] == "<phone:13800138000>"


def test_build_page_sql_strips_semicolon_and_paginates():
    sql = build_page_sql("SELECT a AS x, sum(b) AS m FROM t GROUP BY a;", "x ASC, m DESC", 5000, 10000)
    assert sql.endswith("LIMIT 5000 OFFSET 10000")
    assert "ORDER BY x ASC, m DESC" in sql
    assert ";" not in sql
    with pytest.raises(ValueError):
        build_page_sql("SELECT 1 AS x", "", 10, 0)


class _FakeQuery:
    def __init__(self, row: ExportJob | None):
        self.row = row
        self.filters: list[Any] = []

    def filter(self, *conds: Any) -> "_FakeQuery":
        self.filters.extend(conds)
        return self

    def first(self) -> ExportJob | None:
        return self.row

    def update(self, vals: dict, synchronize_session: bool = False) -> int:
        if self.row is not None and not self.row.download_token_used:
            for k, v in vals.items():
                setattr(self.row, k, v)
            return 1
        return 0


class _FakeDB:
    def __init__(self, row: ExportJob | None):
        self.row = row
        self.committed = False
        self.rolled_back = False
        self.write_audits = 0

    def get(self, model: Any, pk: Any) -> ExportJob | None:
        return self.row

    def query(self, model: Any) -> _FakeQuery:
        return _FakeQuery(self.row)

    def commit(self) -> None:
        self.committed = True

    def rollback(self) -> None:
        self.rolled_back = True

    def close(self) -> None:
        pass


def _make_job(user_id: int = 1, **kw: Any) -> ExportJob:
    now = datetime.now(timezone.utc)
    row = ExportJob(
        id=1,
        job_no="exp_testunit1",
        user_id=user_id,
        username="owner",
        target_type="metric",
        target_key="output_qty",
        format="csv",
        query_json={"limit": 100},
        target_version=1,
        status="succeeded",
        attempts=1,
        row_count=100,
        file_size=1234,
        file_sha256="a" * 64,
        bucket="datahub-lake",
        object_key="exports/2026/12/24/exp_testunit1.csv",
        columns_json=[],
        masks_applied=[],
        error_message="",
        download_token_hash="",
        download_token_expires_at=None,
        download_token_used=False,
        expires_at=now + timedelta(hours=24),
        created_at=now,
        updated_at=now,
    )
    for k, v in kw.items():
        setattr(row, k, v)
    return row


def test_redeem_token_owner_isolation_and_single_use(monkeypatch):
    owner = SimpleNamespace(id=1, username="owner")
    other = SimpleNamespace(id=2, username="other", is_superuser=True)
    token = "tok_" + "x" * 40
    row = _make_job(1, download_token_hash=svc._token_hash(token), download_token_expires_at=datetime.now(timezone.utc) + timedelta(minutes=5))
    fake_db = _FakeDB(row)
    monkeypatch.setattr(svc, "SessionLocal", lambda: fake_db)

    # 非属主（即使超管）拿 token 也 403，且绝不消耗令牌
    with pytest.raises(ApiError) as e_forbid:
        svc.redeem_download_token(token, other)
    assert e_forbid.value.http_status == 403 and e_forbid.value.error == "EXPORT_FORBIDDEN"
    assert row.download_token_used is False

    # 属主首次兑换成功，写审计并提交
    monkeypatch.setattr(svc, "write_audit", lambda *a, **k: None)
    info = svc.redeem_download_token(token, owner)
    assert info["object_key"] == row.object_key and info["file_size"] == 1234
    assert row.download_token_used is True and fake_db.committed is True

    # 第二次兑换 → 410 EXPORT_LINK_USED
    with pytest.raises(ApiError) as e_used:
        svc.redeem_download_token(token, owner)
    assert e_used.value.http_status == 410 and e_used.value.error == "EXPORT_LINK_USED"

    # 未知 token → 404
    fake_missing = _FakeDB(None)
    monkeypatch.setattr(svc, "SessionLocal", lambda: fake_missing)
    with pytest.raises(ApiError) as e_nf:
        svc.redeem_download_token(token, owner)
    assert e_nf.value.http_status == 404


def test_redeem_expired_token_returns_410(monkeypatch):
    owner = SimpleNamespace(id=1, username="owner")
    token = "tok_" + "y" * 40
    row = _make_job(1, download_token_hash=svc._token_hash(token), download_token_expires_at=datetime.now(timezone.utc) - timedelta(seconds=1))
    monkeypatch.setattr(svc, "SessionLocal", lambda: _FakeDB(row))
    with pytest.raises(ApiError) as ei:
        svc.redeem_download_token(token, owner)
    assert ei.value.http_status == 410 and ei.value.error == "EXPORT_LINK_EXPIRED"


def test_get_owned_non_owner_returns_403_and_missing_404():
    fake_db = _FakeDB(_make_job(user_id=1))
    with pytest.raises(ApiError) as e1:
        svc._get_owned(fake_db, SimpleNamespace(id=99), 123)
    assert e1.value.http_status == 403
    fake_db.row = None
    with pytest.raises(ApiError) as e2:
        svc._get_owned(fake_db, SimpleNamespace(id=1), 123)
    assert e2.value.http_status == 404
