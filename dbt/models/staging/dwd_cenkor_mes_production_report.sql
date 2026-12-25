{{ config(
    enabled=var('include_mes', false),
    materialized='table', engine='ReplacingMergeTree(updated_at)', order_by='report_id') }}

-- 真实 cenkor_mes 报工明细：产量口径对齐 MES 首页（status='qc_approved' 的 good_qty 按报工日期汇总）。
-- cenkor_mes 无产线表，line_id 落到车间粒度并与 workshop_id 同值，统一映射到 900000~989999 命名空间，避免与 demo（1~20）冲突。

WITH r AS (
    SELECT * FROM {{ source('cenkor_mes', 'ods_cenkor_mes_report') }} FINAL
),
t AS (
    SELECT * FROM {{ source('cenkor_mes', 'ods_cenkor_mes_task') }} FINAL
),
p AS (
    SELECT * FROM {{ source('cenkor_mes', 'ods_cenkor_mes_process') }} FINAL
),
e AS (
    SELECT * FROM {{ source('cenkor_mes', 'ods_cenkor_mes_equipment') }} FINAL
),
base AS (
    SELECT
        toInt64(coalesce(r.id, 0))                 AS report_id,
        concat('RPT-', toString(coalesce(r.id, 0))) AS report_no,
        toInt64(coalesce(t.work_order_id, 0))       AS order_id,
        toInt64(coalesce(r.task_id, 0))             AS task_id,
        toInt32(coalesce(t.equipment_id, 0))        AS machine_id,
        toString(coalesce(e.name, ''))              AS machine_name,
        toInt32(coalesce(r.report_user_id, 0))      AS employee_id,
        ''                                        AS shift,
        toInt32(coalesce(r.good_qty, 0))           AS good_qty,
        toInt32(coalesce(r.bad_qty, 0))            AS scrap_qty,
        toInt64(0)                                AS run_minutes,
        toDate(coalesce(r.created_at, toDateTime(0))) AS report_date,
        coalesce(r.created_at, toDateTime(0))       AS reported_at,
        if(coalesce(r.good_qty, 0) < 0, 1, 0)      AS is_invalid_qty,
        toInt32(coalesce(r.good_qty, 0) + coalesce(r.bad_qty, 0)) AS total_qty,
        toString(coalesce(r.status, ''))            AS status,
        toString(coalesce(nullIf(p.workshop, ''), nullIf(e.workshop, ''), '未分车间')) AS workshop_name,
        coalesce(r.updated_at, r.created_at, toDateTime(0)) AS updated_at
    FROM r
    LEFT JOIN t ON r.task_id = t.id
    LEFT JOIN p ON t.process_id = p.id
    LEFT JOIN e ON t.equipment_id = e.id
)
SELECT
    report_id,
    report_no,
    order_id,
    task_id,
    machine_id,
    machine_name,
    employee_id,
    shift,
    good_qty,
    scrap_qty,
    run_minutes,
    report_date,
    reported_at,
    is_invalid_qty,
    total_qty,
    status,
    toInt32(900000 + (cityHash64(workshop_name) % 90000)) AS workshop_id,
    workshop_name,
    toInt32(900000 + (cityHash64(workshop_name) % 90000)) AS line_id,
    workshop_name AS line_name,
    updated_at
FROM base
