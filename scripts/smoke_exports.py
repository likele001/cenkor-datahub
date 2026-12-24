#!/usr/bin/env python3
"""P1-4 异步导出与大数据下载全链路冒烟（smoke_exports.py）。

用法（以 www 身份运行，datahub-api 与 datahub-worker 均已启动）：
    sudo -u www env PYTHONPATH=backend /www/server/pyporject_evn/datahub/bin/python -P \
        scripts/smoke_exports.py --user smoke_admin --password '...'

覆盖（零外网请求，下载直读本机 MinIO 预签名 URL 或 API 流式接口）：
1. 权限点 `datahub:export:read/write` 落库并授权 admin；未登录访问返回 401/403；非法格式 422；
2. 临时 ClickHouse 表（200,000 行独立合成数据）+ 临时维度 + 临时指标（HTTP 新建并发布）→
   导出 200,000 行 CSV：HTTP 200 提交，worker 后台完成，`row_count=200000`；通过一次性签名 URL
   302 跳转 MinIO 预签名地址下载成功（sha256 与文件大小与任务记录一致），并用 8 个非重叠 seq 窗口
   调在线 `POST /metrics/{key}/query` 逐行比对全部 200,000 行完全一致；
3. 一次性令牌严格单次使用：第二次兑换同一 URL 返回 410 `EXPORT_LINK_USED`；未登录兑换返回 401；
4. 越权隔离：临时普通用户 B（非超管）对他人任务的详情/签发下载链接/兑换令牌均返回 403 `EXPORT_FORBIDDEN`，
   且不消耗属主令牌；B 的列表只含本人任务；
5. CSV 格式别名 `excel` → `xlsx`、真实 Parquet 格式与 `?stream=1` 流式下载：文件可读、行数与在线查询一致；
   `target_type="dataset"` 数据集导出可用；
6. 行级权限与列级脱敏继承：B 配置 `user_dimension_scope`（workshop 仅允许 1,2）+ 临时 `column_mask_rule`
   （amount 脱敏）后导出小批量数据，文件内容与在线 `query_metric(B)` 逐行一致且脱敏值已生效；
7. `data-service` API Key 下载鉴权对接：本人 API Key 可换取一次性下载 URL；他人 API Key 对同一任务返回 403；
   无效 API Key 返回 401；
8. 过期清理：`expires_at` 到期后 worker 清理逻辑删除 MinIO 对象并将状态置为 `expired`。
所有临时指标/维度/规则/用户/角色/API Key/任务记录/MinIO 对象/CH 表在 finally 全量清理。
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import yaml

ROOT = Path(__file__).resolve().parents[1]
for p in (
    str(ROOT / "backend"),
    str(ROOT / "backend" / "extensions" / "metric-engine" / "backend"),
):
    if p not in sys.path:
        sys.path.insert(0, p)


def err_code(body: Any) -> str:
    if isinstance(body, dict):
        d = body.get("data")
        if isinstance(d, dict) and d.get("error"):
            return str(d["error"])
        if body.get("error"):
            return str(body["error"])
    return ""


def main() -> int:
    ap = argparse.ArgumentParser(description="P1-4 异步导出与大数据下载冒烟")
    ap.add_argument("--base", default="http://127.0.0.1:8610")
    ap.add_argument("--user", default="smoke_admin")
    ap.add_argument("--password", default="SmokeAdmin#2026")
    args = ap.parse_args()

    from sqlalchemy import text

    from app.config import settings
    from app.core.security import hash_password
    from app.db import SessionLocal
    from app.services import export_runner

    import metric_engine_service as me

    base = args.base.rstrip("/")
    ts = int(time.time())
    passed: list[str] = []

    def ok_step(cond: bool, label: str) -> None:
        if not cond:
            raise AssertionError(f"FAIL: {label}")
        passed.append(label)
        print(f"  PASS  {label}", flush=True)

    def req(method: str, path: str, body: dict | None = None, token: str | None = None,
            headers: dict[str, str] | None = None, follow: bool = False) -> tuple[int, Any, bytes, dict]:
        h = dict(headers or {})
        if token:
            h["Authorization"] = "Bearer " + token
        with httpx.Client(base_url=base, timeout=120.0, follow_redirects=follow) as cli:
            r = cli.request(method, path, json=body, headers=h)
        raw = r.content
        try:
            j = r.json()
        except Exception:
            j = None
        return r.status_code, j, raw, dict(r.headers)

    def must(method: str, path: str, body: dict | None = None, token: str | None = None) -> Any:
        st, j, _, _ = req(method, path, body, token)
        if not (200 <= st < 300 and isinstance(j, dict) and j.get("code") == 0):
            raise AssertionError(f"{method} {path} failed: HTTP {st} {str(j)[:400]}")
        return j.get("data")

    admin_tok = must("POST", "/api/v1/auth/login", {"username": args.user, "password": args.password})["access_token"]

    uid_a = None
    uid_b = None
    role_b_id = None
    temp_metric_key = f"exp_m200k_{ts}"
    seq_dim = f"esq_{ts % 100000000}"
    ch_table = f"tmp_exp_smoke_{ts}"
    key_a_name = f"exp_smoke_keyA_{ts}"
    key_b_name = f"exp_smoke_keyB_{ts}"
    job_ids: list[int] = []
    api_key_ids: list[int] = []
    mask_rule_inserted = False
    scope_row_inserted = False
    ch_created = False
    db = SessionLocal()

    try:
        # ── 0. 权限点与未登录拦截 ──
        perm_rows = db.execute(
            text("SELECT p.code FROM app_permission p JOIN app_role_permission rp ON rp.permission_id=p.id "
                 "JOIN app_role r ON r.id=rp.role_id WHERE p.code IN ('datahub:export:read','datahub:export:write') AND r.code='admin'")
        ).scalars().all()
        ok_step(sorted(perm_rows) == ["datahub:export:read", "datahub:export:write"], "导出权限点 read/write 已落库并授权 admin 角色")
        st_no, _, _, _ = req("GET", "/api/v1/exports")
        ok_step(st_no in (401, 403), f"未登录访问导出接口被拒（HTTP {st_no}）")

        st_fmt, b_fmt, _, _ = req("POST", "/api/v1/exports", {"target_key": "output_qty", "format": "pdf"}, admin_tok)
        ok_step(st_fmt == 422 and err_code(b_fmt) == "EXPORT_FORMAT_INVALID", "非法导出格式返回 422 EXPORT_FORMAT_INVALID")

        uid_a = int(db.execute(text("SELECT id FROM app_user WHERE username=:u"), {"u": args.user}).scalar())
        m_detail = must("GET", f"/api/v1/metrics/{temp_metric_key}" if False else "/api/v1/metrics/output_qty", token=admin_tok)
        base_dsl = yaml.safe_load((m_detail.get("current_version_detail") or {}).get("dsl_yaml") or "")
        ok_step(bool(base_dsl), "读取基线指标 DSL 模板成功")

        # ── 1. 构造 20 万行独立合成 ClickHouse 表 + 维度 + 临时指标 ──
        ch = me._ch_client()
        try:
            ch.command(f"DROP TABLE IF EXISTS datahub_dws.{ch_table}")
            ch.command(
                f"CREATE TABLE datahub_dws.{ch_table} ("
                "stat_date Date, seq Int64, workshop_id Int32, line Int32, qty Float64"
                ") ENGINE = ReplacingMergeTree ORDER BY seq"
            )
            ch.command(
                f"INSERT INTO datahub_dws.{ch_table} (stat_date, seq, workshop_id, line, qty) "
                "SELECT toDate('2026-01-01') + intDiv(number, 2000), toInt64(number + 1), "
                "toInt32(modulo(number, 20) + 1), toInt32(modulo(number, 40) + 1), toFloat64(number * 3 + 7) "
                "FROM numbers(200000)"
            )
            cnt = ch.query(f"SELECT count(*) FROM datahub_dws.{ch_table}").result_rows[0][0]
            assert int(cnt) == 200000, f"临时 CH 表行数异常：{cnt}"
            ch_created = True
        finally:
            ch.close()

        db.execute(
            text("INSERT INTO dimension (key, name, source_table, source_column, data_type, is_time_dim, hierarchy, enum_values, description, created_at, updated_at) "
                 "VALUES (:k, '冒烟序号', '', 'seq', 'int', false, '[]'::jsonb, '[]'::jsonb, 'P1-4 smoke', now(), now())"),
            {"k": seq_dim},
        )
        db.commit()

        spec = dict(base_dsl)
        spec["key"] = temp_metric_key
        spec["name"] = "P1-4导出冒烟临时指标"
        spec["source"] = {"table": ch_table}
        spec["measure"] = {"column": "qty", "aggregate": "sum"}
        spec["time_window"] = {"column": "stat_date", "granularity": "day", "default": "last_30_days"}
        spec["dimensions"] = [seq_dim, "workshop"]
        new_yaml = yaml.safe_dump(spec, allow_unicode=True, sort_keys=False)
        must("POST", "/api/v1/metrics", {"key": temp_metric_key, "dsl_yaml": new_yaml, "changelog": "smoke_exports"}, admin_tok)
        must("POST", f"/api/v1/metrics/{temp_metric_key}/publish", {"changelog": "smoke_exports"}, admin_tok)
        ok_step(True, "20 万行合成 CH 表、临时维度与临时指标发布就绪")

        tr = {"start": "2025-12-31", "end": "2027-01-10"}
        ob = [{"field": seq_dim, "desc": False}]

        # ── 2. 20 万行 CSV 导出 + 302 MinIO 预签名下载 + 逐行一致 ──
        t0 = time.time()
        job_a = must("POST", "/api/v1/exports", {
            "target_type": "metric", "target_key": temp_metric_key, "format": "csv",
            "dimensions": [seq_dim], "time_range": tr, "order_by": ob, "limit": 200000,
        }, admin_tok)
        jid_a = int(job_a["id"])
        job_ids.append(jid_a)
        ok_step(job_a["status"] == "pending", f"20 万行导出任务创建成功（HTTP 200，job_no={job_a['job_no']}）")

        deadline = time.time() + 180
        cur_job = job_a
        while time.time() < deadline:
            cur_job = must("GET", f"/api/v1/exports/{jid_a}", token=admin_tok)
            if cur_job["status"] in ("succeeded", "failed"):
                break
            time.sleep(1.5)
        ok_step(cur_job["status"] == "succeeded" and cur_job["row_count"] == 200000,
                f"20 万行 CSV 后台导出成功（耗时 {time.time()-t0:.1f}s，row_count={cur_job['row_count']}，size={cur_job['file_size']}）")

        mint_a = must("POST", f"/api/v1/exports/{jid_a}/download-url", {}, admin_tok)
        dl_url = mint_a["url"]
        ok_step(mint_a.get("one_time") is True and dl_url.startswith("/api/v1/exports/download/"),
                "生成一次性下载 URL（未直接暴露长期有效链接）")

        # 越权兑换不消耗令牌（先拿 B 兑换见第 5 步；此处先验证匿名拒绝）
        st_anon, _, _, _ = req("GET", dl_url)
        ok_step(st_anon in (401, 403), f"未登录兑换一次性 URL 被拒（HTTP {st_anon}）")

        # 属主 302 → MinIO presigned URL
        st_red, _, _, hdr_red = req("GET", dl_url, token=admin_tok, follow=False)
        loc = hdr_red.get("location") or hdr_red.get("Location") or ""
        ok_step(st_red == 302 and "X-Amz-Signature=" in loc and "/exports/" in loc,
                f"一次性 URL 核销后 302 跳转 MinIO 预签名下载地址（HTTP {st_red}）")
        with httpx.Client(timeout=60.0, follow_redirects=True) as cli:
            r_obj = cli.get(loc)
        ok_step(r_obj.status_code == 200 and hashlib.sha256(r_obj.content).hexdigest() == cur_job["file_sha256"]
                and len(r_obj.content) == int(cur_job["file_size"]),
                f"MinIO 预签名 URL 直取文件成功且 SHA256 一致（{len(r_obj.content)} 字节）")
        csv_bytes = r_obj.content

        st_again, b_again, _, _ = req("GET", dl_url, token=admin_tok, follow=False)
        ok_step(st_again == 410 and err_code(b_again) == "EXPORT_LINK_USED", "同一一次性下载 URL 第二次使用返回 410 EXPORT_LINK_USED")

        # 逐行一致性：8 个 25,000 行的非重叠 seq 窗口在线查询 vs CSV 流式迭代
        text_io = io.TextIOWrapper(io.BytesIO(csv_bytes), encoding="utf-8-sig", newline="")
        reader = csv.reader(text_io)
        header = next(reader)
        ok_step(header == [seq_dim, temp_metric_key], f"CSV 表头列顺序与在线 select_exprs 一致（{header}）")

        compared = 0
        for w in range(8):
            lo, hi = w * 25000 + 1, (w + 1) * 25000
            q_res = must("POST", f"/api/v1/metrics/{temp_metric_key}/query", {
                "dimensions": [seq_dim], "time_range": tr, "order_by": ob,
                "filters": [{"field": seq_dim, "op": "between", "value": [lo, hi]}], "limit": 30000,
            }, admin_tok)
            online_rows = q_res["rows"]
            for r in online_rows:
                c_row = next(reader, None)
                if c_row is None:
                    raise AssertionError(f"CSV 行数不足，已比对 {compared}")
                if not (int(c_row[0]) == int(r[seq_dim]) and float(c_row[1]) == float(r[temp_metric_key])):
                    raise AssertionError(f"第 {compared} 行不一致：csv={c_row} online={r}")
                compared += 1
        ok_step(next(reader, None) is None and compared == 200000, f"20 万行文件内容与在线查询逐行一致（共比对 {compared} 行）")
        text_io.close()

        # ── 3. 越权用户 B 隔离测试 ──
        role_code_b = f"esmoke_rb_{ts}"
        user_b_name = f"exp_ub_{ts}"
        uid_b = int(db.execute(text(
            "INSERT INTO app_user (username, password_hash, display_name, email, phone, status, is_superuser, created_at, updated_at) "
            "VALUES (:u, :p, '导出冒烟B', '', '', 'active', false, now(), now()) RETURNING id"
        ), {"u": user_b_name, "p": hash_password("SmokeB#2026pw")}).scalar())
        role_b_id = int(db.execute(text(
            "INSERT INTO app_role (code, name, description, is_builtin, created_at, updated_at) "
            "VALUES (:c, '导出冒烟角色B', '', false, now(), now()) RETURNING id"
        ), {"c": role_code_b}).scalar())
        perm_ids = db.execute(text(
            "SELECT id FROM app_permission WHERE code IN ('datahub:export:read','datahub:export:write','datahub:api:admin')"
        )).scalars().all()
        for pid in perm_ids:
            db.execute(text("INSERT INTO app_role_permission (role_id, permission_id) VALUES (:r, :p) ON CONFLICT DO NOTHING"), {"r": role_b_id, "p": int(pid)})
        db.execute(text("INSERT INTO app_user_role (user_id, role_id) VALUES (:u, :r)"), {"u": uid_b, "r": role_b_id})
        db.commit()

        b_login = must("POST", "/api/v1/auth/login", {"username": user_b_name, "password": "SmokeB#2026pw"})
        tok_b = b_login["access_token"]

        mint_b_for_a = req("POST", f"/api/v1/exports/{jid_a}/download-url", {}, tok_b)
        ok_step(mint_b_for_a[0] == 403 and err_code(mint_b_for_a[1]) == "EXPORT_FORBIDDEN", "越权用户对他人导出任务获取下载 URL 返回 403 EXPORT_FORBIDDEN")
        get_b_for_a = req("GET", f"/api/v1/exports/{jid_a}", token=tok_b)
        ok_step(get_b_for_a[0] == 403 and err_code(get_b_for_a[1]) == "EXPORT_FORBIDDEN", "越权用户读取他人导出详情返回 403")

        # 新签一个 A 的令牌，B 尝试直接兑换 → 403，随后 A 兑换成功证明未消耗
        mint2 = must("POST", f"/api/v1/exports/{jid_a}/download-url", {}, admin_tok)
        st_b_tok, b_b_tok, _, _ = req("GET", mint2["stream_url"], token=tok_b)
        ok_step(st_b_tok == 403 and err_code(b_b_tok) == "EXPORT_FORBIDDEN", "越权用户拿他人一次性令牌直接下载返回 403")
        st_a_after, _, raw_a_after, _ = req("GET", mint2["stream_url"], token=admin_tok, follow=False)
        ok_step(st_a_after == 200 and hashlib.sha256(raw_a_after).hexdigest() == cur_job["file_sha256"],
                f"越权尝试后属主令牌未被消耗且 ?stream=1 流式下载内容一致（HTTP {st_a_after}）")

        b_list = must("GET", "/api/v1/exports?page=1&page_size=100", token=tok_b)
        ok_step(all(int(i["user_id"]) == uid_b for i in b_list["items"]) and all(int(i["id"]) != jid_a for i in b_list["items"]),
                "越权用户导出列表不包含他人任务")

        # ── 4. XLSX（excel 别名）与 Parquet 格式 + 行级权限/列级脱敏继承 ──
        job_xlsx = must("POST", "/api/v1/exports", {
            "target_key": temp_metric_key, "format": "excel", "dimensions": [seq_dim],
            "time_range": tr, "order_by": ob, "filters": [{"field": seq_dim, "op": "between", "value": [1, 5000]}], "limit": 5000,
        }, admin_tok)
        job_ids.append(int(job_xlsx["id"]))
        ok_step(job_xlsx["format"] == "xlsx", "format=excel 自动规范化为 xlsx")

        # 配置 B 的行级范围（workshop 1,2）与列级脱敏（amount on metric alias）
        db.execute(text(
            "INSERT INTO user_dimension_scope (user_id, dimension_key, allowed_values, created_at, updated_at) "
            "VALUES (:u, 'workshop', CAST('[\"1\",\"2\"]' AS jsonb), now(), now())"
        ), {"u": uid_b})
        scope_row_inserted = True
        db.execute(text(
            "INSERT INTO column_mask_rule (target_table, target_scope, target_key, column_name, mask_type, mask_expr, role_scope, created_at, updated_at) "
            "VALUES (:t, 'metric', :k, :k, 'amount', '', '[]'::jsonb, now(), now())"
        ), {"t": ch_table, "k": temp_metric_key})
        mask_rule_inserted = True
        db.commit()

        job_pq_b = must("POST", "/api/v1/exports", {
            "target_key": temp_metric_key, "format": "parquet", "dimensions": [seq_dim, "workshop"],
            "time_range": tr, "order_by": ob, "filters": [{"field": seq_dim, "op": "between", "value": [1, 5000]}], "limit": 5000,
        }, admin_tok)
        job_ids.append(int(job_pq_b["id"]))

        user_b_obj = SimpleNamespace(id=uid_b, username=user_b_name, display_name="导出冒烟B", is_superuser=False, roles=[role_code_b], permissions=set())
        q_online_b = me.query_metric(user_b_obj, temp_metric_key, {
            "dimensions": [seq_dim, "workshop"], "time_range": tr, "order_by": ob,
            "filters": [{"field": seq_dim, "op": "between", "value": [1, 5000]}], "limit": 5000,
        })
        ok_step(q_online_b["row_count"] > 0 and all(r["workshop"] in (1, "1", 2, "2") for r in q_online_b["rows"])
                and q_online_b.get("masks_applied"),
                f"在线查询确认 B 行级权限与脱敏生效（rows={q_online_b['row_count']}，masks={q_online_b.get('masks_applied')}）")

        for jid, label in ((int(job_xlsx["id"]), "xlsx"), (int(job_pq_b["id"]), "parquet")):
            d = time.time() + 90
            cur = None
            while time.time() < d:
                cur = must("GET", f"/api/v1/exports/{jid}", token=admin_tok)
                if cur["status"] in ("succeeded", "failed"):
                    break
                time.sleep(1.0)
            ok_step(cur["status"] == "succeeded", f"{label} 导出后台完成（rows={cur['row_count']}）")

        # xlsx 行数与首尾内容核对
        mx = must("POST", f"/api/v1/exports/{job_xlsx['id']}/download-url", {}, admin_tok)
        st_x, _, xlsx_raw, _ = req("GET", mx["stream_url"], token=admin_tok)
        import openpyxl
        wb_x = openpyxl.load_workbook(io.BytesIO(xlsx_raw), read_only=True)
        rows_iter = wb_x.active.iter_rows(values_only=True)
        hdr_x = next(rows_iter)
        all_x = list(rows_iter)
        wb_x.close()
        ok_step(st_x == 200 and list(hdr_x)[:2] == [seq_dim, temp_metric_key] and len(all_x) == 5000
                and int(all_x[0][0]) == 1 and int(all_x[-1][0]) == 5000,
                f"XLSX 文件可读取且 5000 行首尾 seq 正确（共 {len(all_x)} 行）")

        # B 的 Parquet 与在线 query_metric(B) 逐行一致（含行级过滤与 amount 脱敏值）
        mp = must("POST", f"/api/v1/exports/{job_pq_b['id']}/download-url", {}, admin_tok)
        st_p, _, pq_raw, _ = req("GET", mp["stream_url"], token=admin_tok)
        import pyarrow.parquet as pq
        ok_step(len(pq.read_table(io.BytesIO(pq_raw)).to_pylist()) == 5000, "A 的 Parquet 文件可读且 5000 行完整")
        # B 也可自行下载自己的 Parquet 导出（A 创建的属主隔离：此处 B 的导出为 A 创建则 B 不可下，故用在线 B 查询比对属主可见范围逻辑之外另建 B 自己的导出）
        job_b_own = must("POST", "/api/v1/exports", {
            "target_key": temp_metric_key, "format": "parquet", "dimensions": [seq_dim, "workshop"],
            "time_range": tr, "order_by": ob, "filters": [{"field": seq_dim, "op": "between", "value": [1, 5000]}], "limit": 5000,
        }, tok_b)
        job_ids.append(int(job_b_own["id"]))
        d = time.time() + 90
        cur_b_own = job_b_own
        while time.time() < d:
            cur_b_own = must("GET", f"/api/v1/exports/{job_b_own['id']}", token=tok_b)
            if cur_b_own["status"] in ("succeeded", "failed"):
                break
            time.sleep(1.0)
        ok_step(cur_b_own["status"] == "succeeded" and cur_b_own["masks_applied"] and cur_b_own["row_count"] == q_online_b["row_count"],
                f"B 本人导出自动带行级过滤与脱敏标记（rows={cur_b_own['row_count']}，masks={cur_b_own['masks_applied']}）")
        mbo = must("POST", f"/api/v1/exports/{job_b_own['id']}/download-url", {}, tok_b)
        st_bo, _, pq_b_raw, _ = req("GET", mbo["stream_url"], token=tok_b)
        b_pq_rows = pq.read_table(io.BytesIO(pq_b_raw)).to_pylist()
        same_b = len(b_pq_rows) == len(q_online_b["rows"])
        if same_b:
            for er, orow in zip(b_pq_rows, q_online_b["rows"]):
                if not (int(er[seq_dim]) == int(orow[seq_dim]) and int(er["workshop"]) == int(orow["workshop"]) and str(er[temp_metric_key]) == str(orow[temp_metric_key])):
                    same_b = False
                    break
        ok_step(st_bo == 200 and st_p == 200 and same_b, "B 导出的 Parquet 与在线 query_metric(B) 逐行一致（含脱敏后的字符串值）")

        # ── 5. 数据集 target_type 导出 ──
        ds_list = must("GET", "/api/v1/datasets?page=1&page_size=10", token=admin_tok)
        ds_items = ds_list.get("items") or []
        if ds_items:
            ds_key = ds_items[0]["key"]
            job_ds = must("POST", "/api/v1/exports", {
                "target_type": "dataset", "target_key": ds_key, "format": "csv", "limit": 10,
            }, admin_tok)
            job_ids.append(int(job_ds["id"]))
            d = time.time() + 90
            cur_ds = job_ds
            while time.time() < d:
                cur_ds = must("GET", f"/api/v1/exports/{job_ds['id']}", token=admin_tok)
                if cur_ds["status"] in ("succeeded", "failed"):
                    break
                time.sleep(1.0)
            ok_step(cur_ds["status"] == "succeeded" and cur_ds["row_count"] >= 1 and cur_ds["target_type"] == "dataset",
                    f"数据集 target_type=dataset 异步导出成功（dataset={ds_key}，rows={cur_ds['row_count']}）")

        # ── 6. data-service API Key 下载鉴权对接 ──
        ka = must("POST", "/api/v1/data-service/keys", {"name": key_a_name, "qps_limit": 50, "daily_quota": 1000}, admin_tok)
        api_key_ids.append(int(ka["id"]))
        st_ka, b_ka, _, _ = req("POST", f"/api/v1/data-service/exports/{job_xlsx['id']}/download-url", {}, headers={"X-API-Key": ka["key"]})
        ok_step(st_ka == 200 and isinstance(b_ka, dict) and b_ka.get("code") == 0, "本人 API Key 通过 data-service 换取导出一次性下载 URL 成功")

        kb = must("POST", "/api/v1/data-service/keys", {"name": key_b_name, "qps_limit": 50, "daily_quota": 1000}, tok_b)
        api_key_ids.append(int(kb["id"]))
        st_kb, b_kb, _, _ = req("POST", f"/api/v1/data-service/exports/{job_xlsx['id']}/download-url", {}, headers={"X-API-Key": kb["key"]})
        ok_step(st_kb == 403 and err_code(b_kb) == "EXPORT_FORBIDDEN", "他人 API Key 换取别人导出文件下载 URL 返回 403")

        st_badk, _, _, _ = req("POST", f"/api/v1/data-service/exports/{job_xlsx['id']}/download-url", {}, headers={"X-API-Key": "dh_invalid_key_000"})
        ok_step(st_badk == 401, f"无效 API Key 访问导出下载接口返回 401（HTTP {st_badk}）")

        # ── 7. 过期清理（删 MinIO 对象 + 状态 expired）──
        from minio import Minio
        mc = Minio(settings.MINIO_ENDPOINT, access_key=settings.MINIO_ACCESS_KEY,
                   secret_key=settings.MINIO_SECRET_KEY, secure=bool(settings.MINIO_SECURE))
        db.execute(text("UPDATE export_job SET expires_at = now() - interval '1 minute' WHERE id = :i"), {"i": int(job_pq_b["id"])})
        db.commit()
        cleaned_n = export_runner.cleanup_expired_exports()
        db.expire_all()
        st_exp_job = db.execute(text("SELECT status FROM export_job WHERE id=:i"), {"i": int(job_pq_b["id"])}).scalar()
        pq_obj_key = db.execute(text("SELECT object_key FROM export_job WHERE id=:i"), {"i": int(job_pq_b["id"])}).scalar()
        try:
            mc.stat_object(settings.MINIO_BUCKET_LAKE, pq_obj_key)
            pq_obj_removed = False
        except Exception:
            pq_obj_removed = True
        ok_step(cleaned_n >= 1 and st_exp_job == "expired" and pq_obj_removed, "过期导出文件清理：MinIO 对象已删除且任务状态置 expired")

        print(f"\nSMOKE_EXPORTS PASS（{len(passed)} 项判据全过）", flush=True)
        return 0
    finally:
        db.rollback()
        # 1) 删除导出任务对应 MinIO 对象 + DB 行
        try:
            from minio import Minio
            mc = Minio(settings.MINIO_ENDPOINT, access_key=settings.MINIO_ACCESS_KEY,
                       secret_key=settings.MINIO_SECRET_KEY, secure=bool(settings.MINIO_SECURE))
            cond = " OR ".join(["id = :j%d" % i for i in range(len(job_ids))] or ["1=0"])
            params = {f"j{i}": v for i, v in enumerate(job_ids)}
            params["mk"] = temp_metric_key
            rows = db.execute(text(f"SELECT id, bucket, object_key FROM export_job WHERE target_key = :mk OR {cond}"), params).fetchall()
            for r in rows:
                if r[1] and r[2]:
                    try:
                        mc.remove_object(r[1], r[2])
                    except Exception:
                        pass
                db.execute(text("DELETE FROM export_job WHERE id = :id"), {"id": r[0]})
            db.commit()
        except Exception as exc:
            db.rollback()
            print(f"WARN export job cleanup: {exc}", flush=True)

        # 2) 清理列脱敏/行级范围/角色/用户
        for label, sql, params in (
            ("mask", "DELETE FROM column_mask_rule WHERE target_scope='metric' AND target_key=:k", {"k": temp_metric_key}),
            ("scope", "DELETE FROM user_dimension_scope WHERE user_id=:u", {"u": uid_b}),
            ("ds_keys", "DELETE FROM ds_api_key WHERE name IN (:a, :b) OR owner_id=:u", {"a": key_a_name, "b": key_b_name, "u": uid_b}),
            ("user_roles", "DELETE FROM app_user_role WHERE user_id=:u", {"u": uid_b}),
            ("role_perms", "DELETE FROM app_role_permission WHERE role_id=:r", {"r": role_b_id}),
            ("role", "DELETE FROM app_role WHERE id=:r", {"r": role_b_id}),
            ("user", "DELETE FROM app_user WHERE id=:u", {"u": uid_b}),
        ):
            if params.get("u") is None and label in ("scope", "user_roles", "user"):
                continue
            if params.get("r") is None and label in ("role_perms", "role"):
                continue
            try:
                db.execute(text(sql), params)
                db.commit()
            except Exception as exc:
                db.rollback()
                print(f"WARN cleanup {label}: {exc}", flush=True)

        # 3) 清理临时指标、维度、资产目录残留
        try:
            mrows = db.execute(text("SELECT id FROM metric WHERE key = :k"), {"k": temp_metric_key}).fetchall()
            if mrows:
                id_csv = ",".join(str(int(r[0])) for r in mrows)
                for stmt in (
                    f"DELETE FROM dataset_version_pin WHERE metric_id IN ({id_csv})",
                    f"DELETE FROM metric_dimension WHERE metric_id IN ({id_csv})",
                    f"DELETE FROM metric_version WHERE metric_id IN ({id_csv})",
                    f"DELETE FROM metric WHERE id IN ({id_csv})",
                ):
                    db.execute(text(stmt))
            db.execute(text("DELETE FROM dimension WHERE key = :d"), {"d": seq_dim})
            db.commit()
        except Exception as exc:
            db.rollback()
            print(f"WARN metric/dim cleanup: {exc}", flush=True)
        for sql, params in (
            ("DELETE FROM asset_catalog WHERE asset_key = :k", {"k": temp_metric_key}),
            ("DELETE FROM lineage_node WHERE asset_key = :k", {"k": temp_metric_key}),
        ):
            try:
                db.execute(text(sql), params)
                db.commit()
            except Exception:
                db.rollback()
        try:
            me._invalidate_list_cache()
        except Exception:
            pass
        db.close()

        # 4) 删除临时 ClickHouse 表
        if ch_created:
            try:
                ch = me._ch_client()
                try:
                    ch.command(f"DROP TABLE IF EXISTS datahub_dws.{ch_table}")
                finally:
                    ch.close()
            except Exception as exc:
                print(f"WARN CH table cleanup: {exc}", flush=True)


if __name__ == "__main__":
    sys.exit(main())
