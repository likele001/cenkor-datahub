"""datahub_demo 示范源造数脚本（12 篇第 7 节）。

覆盖域：生产 / 质量 / 设备 / 仓储 / 采购 / 主数据，共 18 张表、约 24 万行。
要求：时间连续 90 天无断档；注入可控异常（负数量、分母为 0）；含中文与特殊字符；
幂等（--reset 可重建）。

用法：
    # unix socket（宝塔/MariaDB 本机 root 免密）
    python scripts/seed_demo_source.py --socket /run/mysqld/mysqld.sock --reset
    # TCP
    python scripts/seed_demo_source.py --host 127.0.0.1 --port 3306 \
        --user root --password '***' --reset
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any, Iterable

RNG = random.Random(20261221)

# ---------------- 维度样例 ----------------
WORKSHOPS = [
    ("WS01", "冲压车间"),
    ("WS02", "焊装车间"),
    ("WS03", "涂装车间"),
    ("WS04", "总装车间"),
    ("WS05", "包装车间"),
]

LINE_SUFFIX = ["A线", "B线", "C线", "D线"]

PRODUCT_NAMES = [
    "前门内板", "后门内板", "侧围外板", "发动机罩", "行李箱盖",
    "左前立柱", "右前立柱", "门槛加强板", "座椅横梁", "仪表板支架",
    "螺栓 M8×25", "螺母 M10", "垫片 φ20", "卡扣 #A3", "密封条 3m",
]

SURNAMES = "赵钱孙李周吴郑王冯陈褚卫蒋沈韩杨朱秦尤许何吕施张孔曹严华金魏陶姜"
GIVEN = ["建国", "秀英", "志强", "丽娟", "伟", "敏", "静", "磊", "洋", "艳", "勇", "娜"]

DEFECT_TYPES = [
    ("DT01", "尺寸超差", "尺寸"),
    ("DT02", "毛刺", "外观"),
    ("DT03", "划伤", "外观"),
    ("DT04", "变形", "形状"),
    ("DT05", "焊点虚焊", "焊接"),
    ("DT06", "漏焊", "焊接"),
    ("DT07", "色差", "涂装"),
    ("DT08", "流挂", "涂装"),
    ("DT09", "装配错件", "装配"),
    ("DT10", "漏装", "装配"),
]


def _name() -> str:
    return RNG.choice(SURNAMES) + RNG.choice(GIVEN)


def _dt(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, hour % 24, minute)


def _chunked(rows: list[tuple], size: int = 5000) -> Iterable[list[tuple]]:
    for i in range(0, len(rows), size):
        yield rows[i : i + size]


DDL = {
    "workshop": """
        CREATE TABLE workshop (
            id INT PRIMARY KEY,
            workshop_code VARCHAR(16) NOT NULL,
            workshop_name VARCHAR(64) NOT NULL,
            manager VARCHAR(32) NOT NULL DEFAULT '',
            created_at DATETIME NOT NULL,
            updated_at DATETIME NOT NULL,
            KEY ix_workshop_code (workshop_code)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """,
    "line": """
        CREATE TABLE `line` (
            id INT PRIMARY KEY,
            line_code VARCHAR(16) NOT NULL,
            line_name VARCHAR(64) NOT NULL,
            workshop_id INT NOT NULL,
            capacity_per_hour DECIMAL(10,2) NOT NULL DEFAULT 0,
            status VARCHAR(16) NOT NULL DEFAULT 'running',
            created_at DATETIME NOT NULL,
            updated_at DATETIME NOT NULL,
            KEY ix_line_workshop (workshop_id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """,
    "machine": """
        CREATE TABLE machine (
            id INT PRIMARY KEY,
            machine_code VARCHAR(32) NOT NULL,
            machine_name VARCHAR(64) NOT NULL,
            line_id INT NOT NULL,
            machine_type VARCHAR(32) NOT NULL,
            rated_capacity DECIMAL(12,2) NOT NULL DEFAULT 0,
            commissioned_on DATE NULL,
            created_at DATETIME NOT NULL,
            updated_at DATETIME NOT NULL,
            KEY ix_machine_line (line_id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """,
    "employee": """
        CREATE TABLE employee (
            id INT PRIMARY KEY,
            emp_no VARCHAR(32) NOT NULL,
            emp_name VARCHAR(32) NOT NULL,
            workshop_id INT NOT NULL,
            position VARCHAR(32) NOT NULL,
            hired_on DATE NULL,
            created_at DATETIME NOT NULL,
            updated_at DATETIME NOT NULL,
            KEY ix_employee_workshop (workshop_id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """,
    "product": """
        CREATE TABLE product (
            id INT PRIMARY KEY,
            product_code VARCHAR(32) NOT NULL,
            product_name VARCHAR(128) NOT NULL,
            category VARCHAR(32) NOT NULL,
            unit VARCHAR(16) NOT NULL DEFAULT '件',
            std_cost DECIMAL(18,4) NOT NULL DEFAULT 0,
            created_at DATETIME NOT NULL,
            updated_at DATETIME NOT NULL,
            KEY ix_product_code (product_code)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """,
    "defect_type": """
        CREATE TABLE defect_type (
            id INT PRIMARY KEY,
            defect_code VARCHAR(16) NOT NULL,
            defect_name VARCHAR(64) NOT NULL,
            defect_group VARCHAR(32) NOT NULL,
            created_at DATETIME NOT NULL,
            updated_at DATETIME NOT NULL,
            KEY ix_defect_code (defect_code)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """,
    "work_order": """
        CREATE TABLE work_order (
            id BIGINT PRIMARY KEY,
            order_no VARCHAR(32) NOT NULL,
            product_id INT NOT NULL,
            line_id INT NOT NULL,
            workshop_id INT NOT NULL,
            plan_qty INT NOT NULL,
            finished_qty INT NOT NULL DEFAULT 0,
            defect_qty INT NOT NULL DEFAULT 0,
            status VARCHAR(16) NOT NULL DEFAULT 'created',
            planned_start DATETIME NOT NULL,
            planned_end DATETIME NOT NULL,
            actual_start DATETIME NULL,
            actual_end DATETIME NULL,
            created_at DATETIME NOT NULL,
            updated_at DATETIME NOT NULL,
            KEY ix_wo_line_start (line_id, planned_start),
            KEY ix_wo_product (product_id),
            KEY ix_wo_updated (updated_at)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """,
    "production_report": """
        CREATE TABLE production_report (
            id BIGINT PRIMARY KEY,
            report_no VARCHAR(32) NOT NULL,
            order_id BIGINT NOT NULL,
            machine_id INT NOT NULL,
            employee_id INT NOT NULL,
            shift VARCHAR(16) NOT NULL,
            good_qty INT NOT NULL DEFAULT 0,
            scrap_qty INT NOT NULL DEFAULT 0,
            run_minutes INT NOT NULL DEFAULT 0,
            reported_at DATETIME NOT NULL,
            created_at DATETIME NOT NULL,
            updated_at DATETIME NOT NULL,
            KEY ix_pr_order (order_id),
            KEY ix_pr_reported (reported_at),
            KEY ix_pr_machine (machine_id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """,
    "line_shift": """
        CREATE TABLE line_shift (
            id BIGINT PRIMARY KEY,
            line_id INT NOT NULL,
            shift_date DATE NOT NULL,
            shift VARCHAR(16) NOT NULL,
            planned_minutes INT NOT NULL DEFAULT 480,
            downtime_minutes INT NOT NULL DEFAULT 0,
            output_qty INT NOT NULL DEFAULT 0,
            created_at DATETIME NOT NULL,
            updated_at DATETIME NOT NULL,
            KEY ix_ls_line_date (line_id, shift_date)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """,
    "inspection": """
        CREATE TABLE inspection (
            id BIGINT PRIMARY KEY,
            inspect_no VARCHAR(32) NOT NULL,
            order_id BIGINT NOT NULL,
            inspect_type VARCHAR(16) NOT NULL,
            sample_qty INT NOT NULL,
            defect_qty INT NOT NULL DEFAULT 0,
            result VARCHAR(16) NOT NULL,
            inspected_at DATETIME NOT NULL,
            inspector_id INT NOT NULL,
            created_at DATETIME NOT NULL,
            updated_at DATETIME NOT NULL,
            KEY ix_insp_order (order_id),
            KEY ix_insp_at (inspected_at)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """,
    "defect_record": """
        CREATE TABLE defect_record (
            id BIGINT PRIMARY KEY,
            order_id BIGINT NOT NULL,
            defect_code VARCHAR(16) NOT NULL,
            defect_qty INT NOT NULL DEFAULT 0,
            found_at DATETIME NOT NULL,
            process_step VARCHAR(32) NOT NULL,
            created_at DATETIME NOT NULL,
            updated_at DATETIME NOT NULL,
            KEY ix_dr_order (order_id),
            KEY ix_dr_code (defect_code)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """,
    "rework": """
        CREATE TABLE rework (
            id BIGINT PRIMARY KEY,
            order_id BIGINT NOT NULL,
            rework_qty INT NOT NULL DEFAULT 0,
            reason VARCHAR(64) NOT NULL DEFAULT '',
            started_at DATETIME NOT NULL,
            finished_at DATETIME NULL,
            cost DECIMAL(18,4) NOT NULL DEFAULT 0,
            created_at DATETIME NOT NULL,
            updated_at DATETIME NOT NULL,
            KEY ix_rw_order (order_id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """,
    "equipment_run": """
        CREATE TABLE equipment_run (
            id BIGINT PRIMARY KEY,
            machine_id INT NOT NULL,
            run_date DATE NOT NULL,
            start_at DATETIME NOT NULL,
            end_at DATETIME NOT NULL,
            run_minutes INT NOT NULL DEFAULT 0,
            ideal_minutes INT NOT NULL DEFAULT 0,
            output_qty INT NOT NULL DEFAULT 0,
            created_at DATETIME NOT NULL,
            updated_at DATETIME NOT NULL,
            KEY ix_er_machine_date (machine_id, run_date)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """,
    "equipment_fault": """
        CREATE TABLE equipment_fault (
            id BIGINT PRIMARY KEY,
            machine_id INT NOT NULL,
            fault_code VARCHAR(16) NOT NULL,
            fault_desc VARCHAR(255) NOT NULL DEFAULT '',
            occurred_at DATETIME NOT NULL,
            repaired_at DATETIME NULL,
            downtime_minutes INT NOT NULL DEFAULT 0,
            created_at DATETIME NOT NULL,
            updated_at DATETIME NOT NULL,
            KEY ix_ef_machine (machine_id),
            KEY ix_ef_occurred (occurred_at)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """,
    "stock_snapshot": """
        CREATE TABLE stock_snapshot (
            id BIGINT PRIMARY KEY,
            snapshot_date DATE NOT NULL,
            product_id INT NOT NULL,
            warehouse_code VARCHAR(16) NOT NULL,
            on_hand_qty DECIMAL(18,4) NOT NULL DEFAULT 0,
            on_hand_amount DECIMAL(18,4) NOT NULL DEFAULT 0,
            last_move_at DATETIME NULL,
            created_at DATETIME NOT NULL,
            updated_at DATETIME NOT NULL,
            KEY ix_ss_date_product (snapshot_date, product_id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """,
    "stock_move": """
        CREATE TABLE stock_move (
            id BIGINT PRIMARY KEY,
            move_no VARCHAR(32) NOT NULL,
            move_type VARCHAR(16) NOT NULL,
            product_id INT NOT NULL,
            warehouse_code VARCHAR(16) NOT NULL,
            qty DECIMAL(18,4) NOT NULL DEFAULT 0,
            moved_at DATETIME NOT NULL,
            ref_order_no VARCHAR(32) NOT NULL DEFAULT '',
            created_at DATETIME NOT NULL,
            updated_at DATETIME NOT NULL,
            KEY ix_sm_product_at (product_id, moved_at),
            KEY ix_sm_type (move_type)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """,
    "purchase_order": """
        CREATE TABLE purchase_order (
            id BIGINT PRIMARY KEY,
            po_no VARCHAR(32) NOT NULL,
            supplier_code VARCHAR(16) NOT NULL,
            product_id INT NOT NULL,
            qty DECIMAL(18,4) NOT NULL DEFAULT 0,
            amount DECIMAL(18,4) NOT NULL DEFAULT 0,
            ordered_on DATE NOT NULL,
            promised_on DATE NOT NULL,
            status VARCHAR(16) NOT NULL DEFAULT 'open',
            created_at DATETIME NOT NULL,
            updated_at DATETIME NOT NULL,
            KEY ix_po_supplier (supplier_code),
            KEY ix_po_ordered (ordered_on)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """,
    "delivery": """
        CREATE TABLE delivery (
            id BIGINT PRIMARY KEY,
            delivery_no VARCHAR(32) NOT NULL,
            po_id BIGINT NOT NULL,
            qty DECIMAL(18,4) NOT NULL DEFAULT 0,
            delivered_on DATE NOT NULL,
            delay_days INT NOT NULL DEFAULT 0,
            created_at DATETIME NOT NULL,
            updated_at DATETIME NOT NULL,
            KEY ix_dl_po (po_id),
            KEY ix_dl_date (delivered_on)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """,
}


def _build(day0: date, days: int) -> dict[str, list[tuple]]:
    """生成全部表数据；返回 表名 → rows。"""
    now = datetime.now().replace(microsecond=0)
    out: dict[str, list[tuple]] = {}

    # ---- 主数据 ----
    workshops = []
    for i, (code, name) in enumerate(WORKSHOPS, start=1):
        workshops.append((i, code, name, _name(), now, now))

    lines = []
    line_ws: dict[int, int] = {}
    lid = 0
    for ws_id, (_, _) in enumerate(WORKSHOPS, start=1):
        for suffix in LINE_SUFFIX:
            lid += 1
            line_ws[lid] = ws_id
            lines.append(
                (
                    lid,
                    f"L{lid:03d}",
                    f"{WORKSHOPS[ws_id - 1][1]}{suffix}",
                    ws_id,
                    Decimal(RNG.choice([60, 90, 120, 150])),
                    "running",
                    now,
                    now,
                )
            )

    machines = []
    machine_line: dict[int, int] = {}
    machine_types = ["冲压机", "焊机", "喷涂机", "装配台", "检测台"]
    for mid in range(1, 201):
        line_id = (mid - 1) % len(lines) + 1
        machine_line[mid] = line_id
        machines.append(
            (
                mid,
                f"M{mid:04d}",
                f"{machine_types[(mid - 1) % len(machine_types)]}-{mid:03d}",
                line_id,
                machine_types[(mid - 1) % len(machine_types)],
                Decimal(RNG.choice([100, 200, 300, 500])),
                day0 - timedelta(days=RNG.randint(200, 2000)),
                now,
                now,
            )
        )

    employees = []
    positions = ["操作工", "班组长", "质检员", "设备维修", "仓管"]
    for eid in range(1, 201):
        employees.append(
            (
                eid,
                f"E{eid:05d}",
                _name(),
                (eid - 1) % len(WORKSHOPS) + 1,
                positions[(eid - 1) % len(positions)],
                day0 - timedelta(days=RNG.randint(30, 3000)),
                now,
                now,
            )
        )

    products = []
    for pid in range(1, 501):
        base = PRODUCT_NAMES[(pid - 1) % len(PRODUCT_NAMES)]
        # 注入中文标点/特殊字符（编码与导出验证）
        suffix = ["", "（返修）", "/左件", "·加厚", " - 特殊φ", " 阿米巴"][pid % 6]
        products.append(
            (
                pid,
                f"P{pid:05d}",
                f"{base}{suffix}",
                RNG.choice(["冲压件", "焊接件", "涂装件", "总成件", "标准件"]),
                RNG.choice(["件", "套", "千克"]),
                Decimal(RNG.randint(100, 20000)) / Decimal(100),
                now,
                now,
            )
        )

    defect_types = [
        (i, code, name, group, now, now)
        for i, (code, name, group) in enumerate(DEFECT_TYPES, start=1)
    ]

    out["workshop"] = workshops
    out["line"] = lines
    out["machine"] = machines
    out["employee"] = employees
    out["product"] = products
    out["defect_type"] = defect_types

    # ---- 生产：90 天连续 ----
    work_orders: list[tuple] = []
    order_meta: list[tuple[int, int, int, date]] = []  # order_id, line_id, product_id, day
    statuses = ["created", "running", "finished", "closed"]
    per_day = max(5_000 // days, 1)
    oid = 0
    for d in range(days):
        day = day0 + timedelta(days=d)
        for _ in range(per_day):
            oid += 1
            # 保证每天都有单，且末几天仍处于 running（验证增量）
            if d >= days - 2:
                status = RNG.choice(["created", "running"])
            else:
                status = RNG.choices(statuses, weights=[1, 1, 6, 2])[0]
            line_id = RNG.randint(1, len(lines))
            product_id = RNG.randint(1, len(products))
            plan_qty = RNG.choice([50, 100, 200, 300, 500, 1000])
            finished = 0 if status in ("created",) else RNG.randint(int(plan_qty * 0.6), plan_qty)
            defect_qty = 0 if status == "created" else RNG.randint(0, max(1, finished // 20))
            planned_start = _dt(day, RNG.randint(6, 14), RNG.choice([0, 30]))
            planned_end = planned_start + timedelta(hours=RNG.randint(2, 10))
            actual_start = None if status == "created" else planned_start + timedelta(minutes=RNG.randint(-20, 60))
            actual_end = None if status in ("created", "running") else planned_end + timedelta(minutes=RNG.randint(-30, 120))
            work_orders.append(
                (
                    oid,
                    f"WO{day.strftime('%Y%m%d')}{oid:05d}",
                    product_id,
                    line_id,
                    line_ws[line_id],
                    plan_qty,
                    finished,
                    defect_qty,
                    status,
                    planned_start,
                    planned_end,
                    actual_start,
                    actual_end,
                    planned_start - timedelta(hours=2),
                    actual_end or actual_start or planned_start,
                )
            )
            order_meta.append((oid, line_id, product_id, day))
    out["work_order"] = work_orders

    # 报工 5 万条
    reports: list[tuple] = []
    per_day_reports = 50_000 // days
    rid = 0
    for d in range(days):
        day = day0 + timedelta(days=d)
        for k in range(per_day_reports):
            rid += 1
            order = order_meta[(d * per_day_reports + k) % len(order_meta)]
            order_id = order[0]
            line_id = order[1]
            machine_id = ((line_id - 1) * 10) % 200 + 1
            employee_id = RNG.randint(1, len(employees))
            good = RNG.randint(20, 200)
            scrap = RNG.randint(0, 5)
            run_minutes = RNG.randint(240, 480)
            reported_at = _dt(day, RNG.choice([8, 14, 20]))
            reports.append(
                (
                    rid,
                    f"PR{day.strftime('%Y%m%d')}{rid:06d}",
                    order_id,
                    machine_id,
                    employee_id,
                    RNG.choice(["早班", "中班", "夜班"]),
                    good,
                    scrap,
                    run_minutes,
                    reported_at,
                    reported_at,
                    reported_at,
                )
            )
    # 可控异常：负数量 1 条
    reports.append(
        (
            rid + 1,
            f"PR{day0.strftime('%Y%m%d')}{rid + 1:06d}",
            order_meta[0][0],
            1,
            RNG.randint(1, len(employees)),
            "早班",
            -5,
            0,
            60,
            _dt(day0, 9),
            _dt(day0, 9),
            _dt(day0, 9),
        )
    )
    out["production_report"] = reports

    # 班次 1000 条（近期 20 天 × 20 产线 × 2~3 班）
    shifts: list[tuple] = []
    sid = 0
    for d in range(days - 20, days):
        day = day0 + timedelta(days=d)
        for line_id in range(1, len(lines) + 1):
            for shift_name in ("早班", "中班"):
                sid += 1
                planned = 480
                down = RNG.randint(0, 90)
                shifts.append(
                    (
                        sid,
                        line_id,
                        day,
                        shift_name,
                        planned,
                        down,
                        RNG.randint(100, 900),
                        _dt(day, 8),
                        _dt(day, 20),
                    )
                )
    out["line_shift"] = shifts

    # ---- 质量 ----
    inspections: list[tuple] = []
    per_day_insp = 30_000 // days
    iid = 0
    for d in range(days):
        day = day0 + timedelta(days=d)
        for k in range(per_day_insp):
            iid += 1
            order_id = order_meta[(d * per_day_insp + k) % len(order_meta)][0]
            sample_qty = RNG.choice([5, 10, 20, 50])
            defect_qty = RNG.randint(0, min(3, sample_qty))
            inspected_at = _dt(day, RNG.randint(8, 21))
            inspections.append(
                (
                    iid,
                    f"IN{day.strftime('%Y%m%d')}{iid:06d}",
                    order_id,
                    RNG.choice(["首检", "巡检", "终检"]),
                    sample_qty,
                    defect_qty,
                    "pass" if defect_qty == 0 else "fail",
                    inspected_at,
                    RNG.randint(1, len(employees)),
                    inspected_at,
                    inspected_at,
                )
            )
    # 可控异常：分母为 0（sample_qty=0）
    inspections.append(
        (
            iid + 1,
            f"IN{day0.strftime('%Y%m%d')}{iid + 1:06d}",
            order_meta[1][0],
            "巡检",
            0,
            0,
            "pass",
            _dt(day0, 10),
            1,
            _dt(day0, 10),
            _dt(day0, 10),
        )
    )
    out["inspection"] = inspections

    defects: list[tuple] = []
    per_day_defect = 5_000 // days
    did = 0
    for d in range(days):
        day = day0 + timedelta(days=d)
        for k in range(per_day_defect):
            did += 1
            order_id = order_meta[(d * per_day_defect + k) % len(order_meta)][0]
            code, _, _ = DEFECT_TYPES[RNG.randrange(len(DEFECT_TYPES))]
            found_at = _dt(day, RNG.randint(8, 21))
            defects.append(
                (
                    did,
                    order_id,
                    code,
                    RNG.randint(1, 20),
                    found_at,
                    RNG.choice(["冲压", "焊接", "涂装", "装配", "终检"]),
                    found_at,
                    found_at,
                )
            )
    out["defect_record"] = defects

    reworks: list[tuple] = []
    per_day_rework = 2_000 // days
    rwid = 0
    for d in range(days):
        day = day0 + timedelta(days=d)
        for k in range(per_day_rework):
            rwid += 1
            order_id = order_meta[(d * per_day_rework + k) % len(order_meta)][0]
            started = _dt(day, RNG.randint(9, 18))
            finished = started + timedelta(hours=RNG.randint(1, 6))
            reworks.append(
                (
                    rwid,
                    order_id,
                    RNG.randint(1, 10),
                    RNG.choice(["尺寸返修", "补焊", "打磨", "重新喷涂", "更换零件"]),
                    started,
                    finished,
                    Decimal(RNG.randint(500, 20000)) / Decimal(100),
                    started,
                    finished,
                )
            )
    out["rework"] = reworks

    # ---- 设备：9 万条运行 ----
    runs: list[tuple] = []
    per_machine_day = max(90_000 // (len(machines) * days), 1)
    erid = 0
    for mid in range(1, len(machines) + 1):
        for d in range(days):
            day = day0 + timedelta(days=d)
            for k in range(per_machine_day):
                erid += 1
                start = _dt(day, 6 + k * 6)
                run_minutes = RNG.randint(180, 340)
                ideal = RNG.randint(run_minutes, run_minutes + 180)
                end = start + timedelta(minutes=run_minutes)
                runs.append(
                    (
                        erid,
                        mid,
                        day,
                        start,
                        end,
                        run_minutes,
                        ideal,
                        RNG.randint(100, 1200),
                        end,
                        end,
                    )
                )
    out["equipment_run"] = runs

    faults: list[tuple] = []
    per_day_fault = max(1_000 // days, 1)
    efid = 0
    for d in range(days):
        day = day0 + timedelta(days=d)
        for _ in range(per_day_fault):
            efid += 1
            occurred = _dt(day, RNG.randint(6, 22), RNG.choice([0, 15, 30, 45]))
            repaired = occurred + timedelta(minutes=RNG.randint(10, 480))
            faults.append(
                (
                    efid,
                    RNG.randint(1, len(machines)),
                    f"F{RNG.randint(1, 20):02d}",
                    RNG.choice(["主轴异响", "液压压力低", "传感器失效", "传送带打滑", "气缸漏气"]),
                    occurred,
                    repaired,
                    int((repaired - occurred).total_seconds() // 60),
                    occurred,
                    repaired,
                )
            )
    out["equipment_fault"] = faults

    # ---- 仓储 ----
    snapshots: list[tuple] = []
    per_day_snap = max(20_000 // days, 1)
    ssid = 0
    warehouses = ["WH01", "WH02", "WH03", "WH04"]
    for d in range(days):
        day = day0 + timedelta(days=d)
        for k in range(per_day_snap):
            ssid += 1
            product_id = (d * per_day_snap + k) % len(products) + 1
            qty = Decimal(RNG.randint(0, 50000)) / Decimal(100)
            snapshots.append(
                (
                    ssid,
                    day,
                    product_id,
                    warehouses[product_id % len(warehouses)],
                    qty,
                    qty * Decimal(RNG.randint(100, 3000)) / Decimal(100),
                    _dt(day, 18),
                    _dt(day, 23, 55),
                    _dt(day, 23, 55),
                )
            )
    out["stock_snapshot"] = snapshots

    moves: list[tuple] = []
    per_day_move = max(30_000 // days, 1)
    smid = 0
    for d in range(days):
        day = day0 + timedelta(days=d)
        for k in range(per_day_move):
            smid += 1
            product_id = (d * per_day_move + k) % len(products) + 1
            moved_at = _dt(day, RNG.randint(6, 22), RNG.choice([0, 10, 20, 30, 40, 50]))
            moves.append(
                (
                    smid,
                    f"SM{day.strftime('%Y%m%d')}{smid:06d}",
                    RNG.choice(["in", "out", "transfer", "adjust"]),
                    product_id,
                    warehouses[product_id % len(warehouses)],
                    Decimal(RNG.randint(-500, 5000)) / Decimal(100),
                    moved_at,
                    f"WO{day.strftime('%Y%m%d')}{RNG.randint(1, per_day):05d}",
                    moved_at,
                    moved_at,
                )
            )
    out["stock_move"] = moves

    # ---- 采购 ----
    pos: list[tuple] = []
    per_day_po = max(3_000 // days, 1)
    poid = 0
    suppliers = [f"SUP{i:03d}" for i in range(1, 21)]
    for d in range(days):
        day = day0 + timedelta(days=d)
        for k in range(per_day_po):
            poid += 1
            ordered_on = day
            promised = day + timedelta(days=RNG.randint(3, 30))
            pos.append(
                (
                    poid,
                    f"PO{day.strftime('%Y%m%d')}{poid:05d}",
                    suppliers[RNG.randrange(len(suppliers))],
                    (poid % len(products)) + 1,
                    Decimal(RNG.randint(10, 5000)) / Decimal(10),
                    Decimal(RNG.randint(1000, 500000)) / Decimal(100),
                    ordered_on,
                    promised,
                    RNG.choice(["open", "partial", "closed"]),
                    _dt(day, 9),
                    _dt(day, 9),
                )
            )
    out["purchase_order"] = pos

    deliveries: list[tuple] = []
    per_day_dl = max(3_000 // days, 1)
    dlid = 0
    for d in range(days):
        day = day0 + timedelta(days=d)
        for k in range(per_day_dl):
            dlid += 1
            po = pos[(d * per_day_dl + k) % len(pos)]
            po_id = po[0]
            promised: date = po[7]  # type: ignore[assignment]
            delivered_on = promised + timedelta(days=RNG.choice([-3, -1, 0, 0, 1, 2, 5, 12]))
            delay = max((delivered_on - promised).days, 0)
            deliveries.append(
                (
                    dlid,
                    f"DL{day.strftime('%Y%m%d')}{dlid:05d}",
                    po_id,
                    Decimal(RNG.randint(1, 2000)) / Decimal(10),
                    delivered_on,
                    delay,
                    _dt(day, 10),
                    _dt(day, 10),
                )
            )
    out["delivery"] = deliveries

    return out


def _connect(args: argparse.Namespace):
    import pymysql

    kwargs: dict[str, Any] = {"user": args.user, "password": args.password, "charset": "utf8mb4"}
    if args.socket:
        kwargs["unix_socket"] = args.socket
    else:
        kwargs["host"] = args.host
        kwargs["port"] = args.port
        kwargs["connect_timeout"] = 10
    if not args.reset:
        kwargs["database"] = args.database
    return pymysql.connect(**kwargs)


def main() -> int:
    parser = argparse.ArgumentParser(description="datahub_demo 造数")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=3306)
    parser.add_argument("--socket", default=None, help="unix socket 路径（优先于 host/port）")
    parser.add_argument("--user", default="root")
    parser.add_argument("--password", default="")
    parser.add_argument("--database", default="datahub_demo")
    parser.add_argument("--days", type=int, default=90)
    parser.add_argument("--reset", action="store_true", help="先 DROP DATABASE 再重建")
    parser.add_argument("--no-data", action="store_true", help="只建表不造数")
    args = parser.parse_args()

    db = args.database
    conn = _connect(args)
    stats: dict[str, int] = {}
    try:
        with conn.cursor() as cur:
            if args.reset:
                cur.execute(f"DROP DATABASE IF EXISTS `{db}`")
            cur.execute(
                f"CREATE DATABASE IF NOT EXISTS `{db}` "
                "DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
            )
            conn.commit()
            conn.select_db(db)
            for name, ddl in DDL.items():
                cur.execute(f"DROP TABLE IF EXISTS `{name}`")
                cur.execute(ddl)
            conn.commit()
            if args.no_data:
                print(json.dumps({"ok": True, "tables": list(DDL), "rows": 0}, ensure_ascii=False))
                return 0

            day0 = datetime.now().date() - timedelta(days=args.days - 1)
            data = _build(day0, args.days)
            for name, rows in data.items():
                if not rows:
                    stats[name] = 0
                    continue
                placeholders = ",".join(["%s"] * len(rows[0]))
                sql = f"INSERT INTO `{name}` VALUES ({placeholders})"
                for chunk in _chunked(rows):
                    cur.executemany(sql, chunk)
                conn.commit()
                stats[name] = len(rows)
    finally:
        conn.close()

    total = sum(stats.values())
    print(
        json.dumps(
            {
                "ok": True,
                "database": db,
                "days": args.days,
                "range": [str(day0), str(day0 + timedelta(days=args.days - 1))],
                "tables": len(stats),
                "total_rows": total,
                "rows": stats,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
