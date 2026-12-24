{{ config(materialized='table', engine='ReplacingMergeTree(updated_at)', order_by='(stat_date, line_id)') }}

WITH wo AS (
    SELECT * FROM {{ ref('dwd_work_order') }} FINAL
)
SELECT
    wo.planned_date                   AS stat_date,
    wo.line_id                        AS line_id,
    any(wo.line_name)                 AS line_name,
    wo.workshop_id                    AS workshop_id,
    any(wo.workshop_name)             AS workshop_name,
    count()                           AS order_count,
    sum(wo.plan_qty)                  AS plan_qty,
    sum(wo.finished_qty)              AS finished_qty,
    sum(wo.defect_qty)                AS defect_qty,
    if(sum(wo.finished_qty) > 0, sum(wo.defect_qty) / sum(wo.finished_qty), NULL) AS defect_rate,
    if(sum(wo.plan_qty) > 0, sum(wo.finished_qty) / sum(wo.plan_qty), NULL) AS completion_rate,
    now()                             AS updated_at
FROM wo
GROUP BY stat_date, line_id, workshop_id
