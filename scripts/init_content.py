#!/usr/bin/env python3
"""业务内容初始化（P0-2）：幂等填充看板、数据集与钉版、通知通道样例、告警规则、权限样例与质量规则。

安全纪律：
- 默认（无 --reset）：仅创建不存在的项，绝不覆盖客户已改过的布局、钉版、权限或阈值。
- --reset：显式重置内置托管项到默认模板，交互确认或配合 --yes 使用。
- --dry-run：只输出将执行的动作与当前计数，不写库、不发外部通知。

用法：
  python scripts/init_content.py
  python scripts/init_content.py --reset --yes
  python scripts/init_content.py --dry-run
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import secrets
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
EXT = BACKEND / "extensions"


def _bootstrap_paths() -> None:
    os.chdir(BACKEND)
    for p in (
        BACKEND,
        EXT / "metric-engine" / "backend",
        EXT / "governance" / "backend",
        EXT / "dashboard-studio" / "backend",
    ):
        s = str(p)
        if s not in sys.path:
            sys.path.insert(0, s)


def _load_yaml_templates() -> list[dict[str, Any]]:
    import yaml

    tdir = EXT / "dashboard-studio" / "templates"
    items: list[dict[str, Any]] = []
    for f in sorted(tdir.glob("*.yaml")):
        data = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
        if data.get("key") and isinstance(data.get("layout_json"), dict):
            items.append(data)
    return items


# 默认数据集：只绑定共享维度兼容的指标组合（materialized ADS 共用维度列）
DEFAULT_DATASETS: tuple[dict[str, Any], ...] = (
    {
        "key": "production_overview",
        "name": "生产总览数据集",
        "metric_keys": ["output_qty", "plan_qty", "completion_rate", "production_defect_rate"],
        "dimension_keys": ["date", "workshop"],
    },
    {
        "key": "quality_overview",
        "name": "质量分析数据集",
        "metric_keys": ["inspection_defect_rate", "quality_pass_rate", "fail_count", "inspect_count"],
        "dimension_keys": ["date", "workshop"],
    },
    {
        "key": "equipment_overview",
        "name": "设备效能数据集",
        "metric_keys": ["oee", "availability", "performance", "downtime_minutes"],
        "dimension_keys": ["date", "line", "machine"],
    },
)

# 5 类通知通道样例：enabled=False、占位地址、零真实凭据
DEFAULT_CHANNELS: tuple[dict[str, Any], ...] = (
    {
        "key": "notify_webhook",
        "name": "Webhook 样例（未启用）",
        "channel_type": "webhook",
        "config_json": {"url": "https://example.com/webhook/datahub-placeholder"},
        "template_json": {"title": "[DataHub] {title}", "body": "{message}"},
        "events": ["alert.triggered", "quality.failed", "sync.failed"],
    },
    {
        "key": "notify_email",
        "name": "邮件样例（未启用）",
        "channel_type": "email",
        "config_json": {
            "host": "smtp.example.com",
            "port": 465,
            "from_addr": "datahub@example.com",
            "to_addrs": ["ops@example.com"],
        },
        "template_json": {"title": "[DataHub] {title}", "body": "{message}"},
        "events": ["alert.triggered", "quality.failed"],
    },
    {
        "key": "notify_wecom",
        "name": "企业微信机器人样例（未启用）",
        "channel_type": "wecom",
        "config_json": {"webhook_url": "https://example.com/wecom/REPLACE_ME"},
        "template_json": {"title": "[DataHub] {title}", "body": "{message}"},
        "events": ["alert.triggered", "sync.failed"],
    },
    {
        "key": "notify_feishu",
        "name": "飞书机器人样例（未启用）",
        "channel_type": "feishu",
        "config_json": {"webhook_url": "https://example.com/feishu/REPLACE_ME"},
        "template_json": {"title": "[DataHub] {title}", "body": "{message}"},
        "events": ["alert.triggered", "sync.failed"],
    },
    {
        "key": "notify_sms",
        "name": "短信网关样例（未启用）",
        "channel_type": "sms",
        "config_json": {"endpoint": "https://example.com/sms/REPLACE_ME", "phones": ["13800000000"]},
        "template_json": {"title": "{title}", "body": "{message}"},
        "events": ["alert.triggered"],
    },
)

DEFAULT_ALERTS: tuple[dict[str, Any], ...] = (
    {
        "key": "alert_output_below_target",
        "name": "产量低于目标预警",
        "metric_key": "output_qty",
        "comparator": "lt",
        "threshold": 1000,
        "window_min": 1440,
        "channels": ["notify_webhook"],
    },
    {
        "key": "alert_yield_below_threshold",
        "name": "良率低于阈值预警",
        "metric_key": "quality_pass_rate",
        "comparator": "lt",
        "threshold": 95,
        "window_min": 1440,
        "channels": ["notify_webhook", "notify_email"],
    },
    {
        "key": "alert_downtime_exceeds_limit",
        "name": "设备停机超阈值预警",
        "metric_key": "downtime_minutes",
        "comparator": "gt",
        "threshold": 120,
        "window_min": 60,
        "channels": ["notify_wecom", "notify_feishu"],
    },
)


def _resolve_workshop_ids(preferred_names: tuple[str, ...]) -> list[str]:
    """从 DWS 维度字典解析车间名对应的 workshop_id；失败时回退 ['1', '2']。"""
    try:
        import clickhouse_connect
        from app.config import settings

        c = clickhouse_connect.get_client(
            host=settings.CLICKHOUSE_HOST,
            port=settings.CLICKHOUSE_HTTP_PORT,
            username=settings.CLICKHOUSE_USER,
            password=settings.CLICKHOUSE_PASSWORD,
            connect_timeout=5,
            send_receive_timeout=10,
        )
        rows = c.query("SELECT DISTINCT workshop_id, workshop_name FROM datahub_dws.dws_production_output_daily").result_rows
        by_name = {str(name): str(wid) for wid, name in rows}
        ids = [by_name[n] for n in preferred_names if n in by_name]
        return ids or ["1", "2"]
    except Exception:  # noqa: BLE001
        return ["1", "2"]


def main() -> int:
    parser = argparse.ArgumentParser(description="DataHub 业务内容幂等初始化")
    parser.add_argument("--reset", action="store_true", help="覆盖内置托管项为默认模板（需确认）")
    parser.add_argument("--yes", action="store_true", help="配合 --reset 跳过交互确认")
    parser.add_argument("--dry-run", action="store_true", help="只预演不写库")
    parser.add_argument("--viewer-username", default="viewer_demo", help="只读演示账号用户名")
    parser.add_argument("--viewer-password", default=os.environ.get("DATAHUB_VIEWER_PASSWORD", ""), help="只读演示账号初始密码（缺省随机生成）")
    parser.add_argument("--skip-quality-run", action="store_true", help="跳过首次质量全量试跑")
    args = parser.parse_args()

    if args.reset and not args.yes and not args.dry_run:
        if not sys.stdin.isatty():
            print("非交互环境执行 --reset 必须显式加 --yes", file=sys.stderr)
            return 2
        ans = input("确认将内置看板/钉版/告警样例重置为默认模板？输入 YES 继续：")
        if ans.strip() != "YES":
            print("已取消")
            return 1

    _bootstrap_paths()

    import uuid
    from app.core.audit import set_trace_id

    set_trace_id(f"init-content-{uuid.uuid4().hex[:16]}")

    import yaml  # noqa: F401
    from sqlalchemy import text
    from app.db import SessionLocal
    from app.core.security import hash_password
    from app.models.notify import NotifyChannel
    from app.models.rbac import AppRole, AppUser, AppUserRole

    import alert_service
    import authz_service
    import dashboard_service
    import metric_engine_service
    import quality_service
    from metric_engine_models import Dataset, Dimension, Metric

    dry = args.dry_run
    reset = args.reset
    summary: dict[str, Any] = {"dry_run": dry, "reset": reset, "created": [], "updated": [], "skipped": []}

    db = SessionLocal()
    try:
        admin_row = db.query(AppUser).filter(AppUser.username == "admin").first() or db.query(AppUser).order_by(AppUser.id).first()
        if admin_row is None:
            print("未找到管理员账号，请先运行 scripts/create_admin.py", file=sys.stderr)
            return 2
        admin = SimpleNamespace(
            id=admin_row.id,
            username=admin_row.username,
            is_superuser=True,
            roles=["admin"],
            permissions=set(),
        )
        known_dims = {d.key for d in db.query(Dimension).all()}

        # 1) 3 套看板
        templates = {t["key"]: t for t in _load_yaml_templates()}
        versions = {m.key: None for m in db.query(Metric).all()}
        from metric_engine_models import MetricVersion

        for m in db.query(Metric).all():
            if m.current_version_id:
                v = db.get(MetricVersion, m.current_version_id)
                if v is not None:
                    versions[m.key] = v.version_no

        for tpl in templates.values():
            key = tpl["key"]
            layout = copy.deepcopy(tpl["layout_json"])
            for comp in layout.get("components", []):
                data = comp.get("data") or {}
                mk = data.get("metric_key")
                if mk in versions and versions[mk] is not None:
                    data["metric_version"] = versions[mk]
            exists = db.execute(text("SELECT 1 FROM dashboard WHERE key = :k"), {"k": key}).first() is not None
            if dry:
                summary["created" if not exists else "skipped"].append(f"dashboard:{key}")
                continue
            if exists and not reset:
                summary["skipped"].append(f"dashboard:{key}")
                continue
            if not exists:
                dashboard_service.create_dashboard(
                    admin,
                    {
                        "key": key,
                        "name": tpl.get("name") or key,
                        "mode": tpl.get("mode") or "normal",
                        "layout_json": layout,
                        "changelog": "init_content 行业模板初始化",
                    },
                )
                summary["created"].append(f"dashboard:{key}")
            else:
                dashboard_service.update_dashboard(
                    admin, key, {"name": tpl.get("name") or key, "layout_json": layout, "changelog": "init_content --reset"}
                )
                summary["updated"].append(f"dashboard:{key}")
            dashboard_service.publish_dashboard(admin, key)

        # 2) 数据集 + ADS 物化刷新 + output_qty@v1 钉版
        ds_created_keys: list[str] = []
        for spec in DEFAULT_DATASETS:
            key = spec["key"]
            dims = [d for d in spec["dimension_keys"] if d in known_dims]
            exists = db.query(Dataset).filter(Dataset.key == key).first() is not None
            if dry:
                summary["created" if not exists else "skipped"].append(f"dataset:{key}")
                ds_created_keys.append(key)
                continue
            if not exists:
                metric_engine_service.create_dataset(
                    admin,
                    {
                        "key": key,
                        "name": spec["name"],
                        "metric_keys": spec["metric_keys"],
                        "dimension_keys": dims,
                        "refresh_mode": "materialized",
                        "refresh_cron": "15 2 * * *",
                    },
                )
                summary["created"].append(f"dataset:{key}")
            else:
                summary["skipped"].append(f"dataset:{key}")
            ds_created_keys.append(key)

            # 口径钉版示例：production_overview 钉 output_qty@v1
            if key == "production_overview" and (not exists or reset):
                db.expire_all()
                metric_engine_service.update_dataset_pins(
                    admin,
                    key,
                    {"pins": [{"metric": "output_qty", "metric_version": 1, "pinned_reason": "历史看板固定 v1 口径（init_content 示例）"}]},
                )
                summary["updated" if exists else "created"].append(f"dataset_pin:{key}:output_qty@v1")

        # 3) 5 类通知通道（disabled 样例）
        for spec in DEFAULT_CHANNELS:
            row = db.query(NotifyChannel).filter(NotifyChannel.key == spec["key"], NotifyChannel.deleted_at.is_(None)).first()
            if dry:
                summary["created" if not row else "skipped"].append(f"notify_channel:{spec['key']}")
                continue
            if row is None:
                db.add(
                    NotifyChannel(
                        key=spec["key"],
                        name=spec["name"],
                        channel_type=spec["channel_type"],
                        enabled=False,
                        config_json=copy.deepcopy(spec["config_json"]),
                        secret_json_enc="",
                        template_json=copy.deepcopy(spec["template_json"]),
                        events=list(spec["events"]),
                        created_by=admin.id,
                    )
                )
                db.flush()
                summary["created"].append(f"notify_channel:{spec['key']}")
            else:
                summary["skipped"].append(f"notify_channel:{spec['key']}")

        # 4) 告警规则（绑定通知通道；样例默认 enabled=False 避免向占位地址推送）
        db.commit()
        for spec in DEFAULT_ALERTS:
            exists = db.execute(text("SELECT 1 FROM alert_rule WHERE key = :k"), {"k": spec["key"]}).first() is not None
            payload = {
                "metric_key": spec["metric_key"],
                "comparator": spec["comparator"],
                "threshold": spec["threshold"],
                "window_min": spec["window_min"],
                "silence_min": 30,
                "channels": spec["channels"],
                "template_json": {"title": f"{spec['name']}：{{rule_key}}", "body": "当前值 {{value}} 阈值 {{threshold}}"},
                "enabled": False,
            }
            if dry:
                summary["created" if not exists else "skipped"].append(f"alert:{spec['key']}")
                continue
            if not exists:
                alert_service.create_alert(admin, {"key": spec["key"], **payload})
                summary["created"].append(f"alert:{spec['key']}")
            elif reset:
                alert_service.update_alert(admin, spec["key"], payload)
                summary["updated"].append(f"alert:{spec['key']}")
            else:
                summary["skipped"].append(f"alert:{spec['key']}")

        # 5) 只读测试账号 + 行级/列级权限样例
        username = args.viewer_username
        viewer = db.query(AppUser).filter(AppUser.username == username).first()
        viewer_password = args.viewer_password or ("Viewer" + secrets.token_urlsafe(9) + "9a")
        if dry:
            summary["created" if not viewer else "skipped"].append(f"user:{username}")
        else:
            if viewer is None:
                viewer = AppUser(
                    username=username,
                    password_hash=hash_password(viewer_password),
                    display_name="只读演示账号（init_content）",
                    email="",
                    phone="",
                    status="active",
                    is_superuser=False,
                )
                db.add(viewer)
                db.flush()
                summary["created"].append(f"user:{username}")
            role = db.query(AppRole).filter(AppRole.code == "viewer").first()
            if role is not None and db.query(AppUserRole).filter_by(user_id=viewer.id, role_id=role.id).first() is None:
                db.add(AppUserRole(user_id=viewer.id, role_id=role.id))
            db.commit()

            has_scope = db.execute(text("SELECT 1 FROM user_dimension_scope WHERE user_id = :u"), {"u": viewer.id}).first() is not None
            if not has_scope or reset:
                # allowed_values 存维度键值（workshop.source_column = workshop_id），不是中文显示名
                workshop_ids = _resolve_workshop_ids(("冲压车间", "焊装车间"))
                authz_service.set_user_scopes(
                    admin,
                    viewer.id,
                    {"scopes": [{"dimension_key": "workshop", "allowed_values": workshop_ids}]},
                )
                summary["created" if not has_scope else "updated"].append(f"row_scope:{username}:workshop")
            else:
                summary["skipped"].append(f"row_scope:{username}")

            mask_specs = [
                {
                    "target_scope": "table",
                    "target_key": "datahub_dwd.dwd_customer_master",
                    "target_table": "datahub_dwd.dwd_customer_master",
                    "column_name": "contact_phone",
                    "mask_type": "phone",
                    "role_scope": ["admin"]  # role_scope 为免脱敏角色：管理员看明文，其余角色脱敏,
                },
                {
                    "target_scope": "metric",
                    "target_key": "output_qty",
                    "target_table": "dws_production_output_daily",
                    "column_name": "output_qty",
                    "mask_type": "amount",
                    "role_scope": ["admin"]  # role_scope 为免脱敏角色：管理员看明文，其余角色脱敏,
                },
            ]
            for ms in mask_specs:
                ms_exists = (
                    db.execute(
                        text("SELECT 1 FROM column_mask_rule WHERE target_scope=:s AND target_key=:k AND column_name=:c"),
                        {"s": ms["target_scope"], "k": ms["target_key"], "c": ms["column_name"]},
                    ).first()
                    is not None
                )
                if not ms_exists or reset:
                    authz_service.upsert_mask(admin, ms)
                    summary["created" if not ms_exists else "updated"].append(f"mask:{ms['target_key']}.{ms['column_name']}")
                else:
                    summary["skipped"].append(f"mask:{ms['target_key']}.{ms['column_name']}")

        # 6) 预置质量规则全部启用；无运行记录时试跑一次（仅演示库数据，无外发通知）
        preset_keys = [r["key"] for r in quality_service.PRESET_RULES]
        q_updated = db.execute(
            text("UPDATE quality_rule SET enabled = true WHERE key = ANY(:keys) AND enabled = false"),
            {"keys": preset_keys},
        ).rowcount if not dry else 0
        if not dry:
            db.commit()
            if q_updated:
                summary["updated"].append(f"quality_rules_enabled:+{q_updated}")
            run_count = db.execute(text("SELECT count(*) FROM quality_run")).scalar() or 0
            if run_count == 0 and not args.skip_quality_run:
                try:
                    res = quality_service.run_all_rules(user=admin)
                    summary["quality_run_first"] = res.get("total", res) if isinstance(res, dict) else str(res)[:100]
                except Exception as exc:  # noqa: BLE001
                    summary["quality_run_first_error"] = str(exc)[:200]

        if not dry:
            # 汇总真实总数（不受分页限制）
            summary["totals"] = {
                "dashboards": db.execute(text("SELECT count(*) FROM dashboard")).scalar(),
                "datasets": db.execute(text("SELECT count(*) FROM dataset")).scalar(),
                "notify_channels": db.execute(text("SELECT count(*) FROM notify_channel WHERE deleted_at IS NULL")).scalar(),
                "alerts": db.execute(text("SELECT count(*) FROM alert_rule")).scalar(),
                "user_dimension_scopes": db.execute(text("SELECT count(*) FROM user_dimension_scope")).scalar(),
                "column_mask_rules": db.execute(text("SELECT count(*) FROM column_mask_rule")).scalar(),
                "quality_rules_enabled": db.execute(text("SELECT count(*) FROM quality_rule WHERE enabled = true")).scalar(),
                "quality_runs": db.execute(text("SELECT count(*) FROM quality_run")).scalar(),
                "dataset_pins": db.execute(text("SELECT count(*) FROM dataset_version_pin")).scalar(),
            }
            # ADS 物化刷新放在最后（读已提交的数据集与钉版）
            ads_report = {}
            for key in ds_created_keys:
                try:
                    r = metric_engine_service.refresh_dataset(admin, key, {})
                    ads_report[key] = r.get("status", "ok") if isinstance(r, dict) else "ok"
                except Exception as exc:  # noqa: BLE001
                    ads_report[key] = f"error:{str(exc)[:120]}"
            summary["ads_refresh"] = ads_report

        db.close()
    except Exception:
        db.rollback()
        db.close()
        raise

    print(json.dumps(summary, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
