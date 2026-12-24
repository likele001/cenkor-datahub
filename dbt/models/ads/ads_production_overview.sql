{{ config(materialized='table', engine='ReplacingMergeTree(updated_at)', order_by='(stat_month, workshop_id)') }}

WITH wo AS (
    SELECT * FROM {{ ref('dwd_work_order') }} FINAL
),
i AS (
    SELECT order_id, toStartOfMonth(inspected_at) AS stat_month, count() AS inspect_count
    FROM {{ source('ods', 'ods_datahub_demo_inspection') }} FINAL
    GROUP BY order_id, stat_month
),
insp AS (
    SELECT wo.workshop_id AS workshop_id, i.stat_month AS stat_month, sum(i.inspect_count) AS inspect_count
    FROM i
    LEFT JOIN wo ON i.order_id = wo.order_id
    GROUP BY wo.workshop_id, i.stat_month
),
ord AS (
    SELECT
        toStartOfMonth(planned_start) AS stat_month,
        workshop_id                   AS workshop_id,
        any(workshop_name)            AS workshop_name,
        count()                       AS order_count,
        sum(plan_qty)                 AS plan_qty,
        sum(finished_qty)             AS finished_qty,
        sum(defect_qty)               AS defect_qty
    FROM wo
    GROUP BY stat_month, workshop_id
)
SELECT
    o.stat_month                                    AS stat_month,
    o.workshop_id                                   AS workshop_id,
    o.workshop_name                                 AS workshop_name,
    o.order_count                                   AS order_count,
    o.plan_qty                                      AS plan_qty,
    o.finished_qty                                  AS finished_qty,
    o.defect_qty                                    AS defect_qty,
    if(o.finished_qty > 0, o.defect_qty / o.finished_qty, NULL) AS defect_rate,
    if(o.plan_qty > 0, o.finished_qty / o.plan_qty, NULL)       AS completion_rate,
    coalesce(insp.inspect_count, 0)                 AS inspect_count,
    now()                                           AS updated_at
FROM ord o
LEFT JOIN insp ON o.workshop_id = insp.workshop_id AND o.stat_month = insp.stat_month
