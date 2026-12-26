{{ config(
    enabled=var('include_mes', false),
    materialized='table', engine='ReplacingMergeTree(updated_at)', order_by='order_id') }}

-- 真实 cenkor_mes 工单明细：数量列 qty -> plan_qty；车间取首道工序所在车间，无工序回退设备车间/未分车间。

WITH wo AS (
    SELECT * FROM {{ source('cenkor_mes', 'ods_cenkor_mes_work_order') }} FINAL
),
p AS (
    SELECT * FROM {{ source('cenkor_mes', 'ods_cenkor_mes_product') }} FINAL
),
t AS (
    SELECT * FROM {{ source('cenkor_mes', 'ods_cenkor_mes_task') }} FINAL
),
proc AS (
    SELECT * FROM {{ source('cenkor_mes', 'ods_cenkor_mes_process') }} FINAL
),
eq AS (
    SELECT * FROM {{ source('cenkor_mes', 'ods_cenkor_mes_equipment') }} FINAL
),
r AS (
    SELECT * FROM {{ source('cenkor_mes', 'ods_cenkor_mes_report') }} FINAL
),
wo_ws AS (
    SELECT
        t.work_order_id AS work_order_id,
        argMin(toString(coalesce(nullIf(p.workshop, ''), nullIf(e.workshop, ''), '未分车间')), toInt32(coalesce(t.seq, 0))) AS workshop_name
    FROM t
    LEFT JOIN proc p ON t.process_id = p.id
    LEFT JOIN eq e ON t.equipment_id = e.id
    GROUP BY t.work_order_id
),
wo_rpt AS (
    SELECT
        t.work_order_id AS work_order_id,
        sum(coalesce(r.good_qty, 0)) AS approved_good_qty,
        sum(coalesce(r.bad_qty, 0))  AS approved_bad_qty
    FROM r
    INNER JOIN t ON r.task_id = t.id
    WHERE r.status = 'qc_approved'
    GROUP BY t.work_order_id
),
base AS (
    SELECT
        toInt64(coalesce(wo.id, 0))                 AS order_id,
        concat('WO-', toString(coalesce(wo.id, 0))) AS order_no,
        toInt64(coalesce(wo.order_id, 0))           AS sales_order_id,
        toInt32(coalesce(wo.product_id, 0))         AS product_id,
        toInt32(coalesce(wo.sku_id, 0))             AS sku_id,
        toString(coalesce(p.name, ''))               AS product_name,
        toString(coalesce(p.category, ''))           AS product_category,
        coalesce(w.workshop_name, '未分车间')         AS workshop_name,
        toInt32(coalesce(wo.qty, 0))                AS plan_qty,
        toInt32(if(wo.status = 'done', coalesce(wo.qty, 0), coalesce(wr.approved_good_qty, 0))) AS finished_qty,
        toInt32(coalesce(wr.approved_bad_qty, 0))   AS defect_qty,
        toInt32(coalesce(wr.approved_good_qty, 0))  AS approved_report_qty,
        toString(coalesce(wo.status, ''))            AS status,
        coalesce(wo.started_at, wo.created_at, toDateTime(0)) AS planned_start,
        coalesce(wo.finished_at, wo.started_at, wo.created_at, toDateTime(0)) AS planned_end,
        wo.started_at                               AS actual_start,
        wo.finished_at                              AS actual_end,
        coalesce(wo.updated_at, wo.created_at, toDateTime(0)) AS updated_at
    FROM wo
    LEFT JOIN p ON wo.product_id = p.id
    LEFT JOIN wo_ws w ON wo.id = w.work_order_id
    LEFT JOIN wo_rpt wr ON wo.id = wr.work_order_id
)
SELECT
    order_id,
    order_no,
    sales_order_id,
    product_id,
    sku_id,
    product_name,
    product_category,
    toInt32(900000 + (cityHash64(workshop_name) % 90000)) AS line_id,
    workshop_name AS line_name,
    toInt32(900000 + (cityHash64(workshop_name) % 90000)) AS workshop_id,
    workshop_name,
    plan_qty,
    finished_qty,
    defect_qty,
    approved_report_qty,
    if(plan_qty > 0, finished_qty / plan_qty, NULL) AS completion_rate,
    status,
    planned_start,
    planned_end,
    toDate(planned_start) AS planned_date,
    toInt64(dateDiff('minute', planned_start, planned_end)) AS planned_minutes,
    actual_start,
    actual_end,
    updated_at
FROM base
