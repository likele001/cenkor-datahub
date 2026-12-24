{{ config(materialized='table', engine='ReplacingMergeTree(updated_at)', order_by='order_id') }}

WITH wo AS (
    SELECT * FROM {{ source('ods', 'ods_datahub_demo_work_order') }} FINAL
),
prod AS (
    SELECT * FROM {{ source('ods', 'ods_datahub_demo_product') }} FINAL
),
ln AS (
    SELECT * FROM {{ source('ods', 'ods_datahub_demo_line') }} FINAL
),
ws AS (
    SELECT * FROM {{ source('ods', 'ods_datahub_demo_workshop') }} FINAL
)
SELECT
    wo.id                                   AS order_id,
    wo.order_no                              AS order_no,
    wo.product_id                            AS product_id,
    p.product_name                           AS product_name,
    p.category                               AS product_category,
    wo.line_id                               AS line_id,
    l.line_name                              AS line_name,
    wo.workshop_id                           AS workshop_id,
    w.workshop_name                          AS workshop_name,
    wo.plan_qty                              AS plan_qty,
    wo.finished_qty                          AS finished_qty,
    wo.defect_qty                            AS defect_qty,
    if(wo.finished_qty > 0, wo.defect_qty / wo.finished_qty, NULL) AS defect_rate,
    wo.status                                AS status,
    wo.planned_start                         AS planned_start,
    wo.planned_end                           AS planned_end,
    toDate(wo.planned_start)                 AS planned_date,
    dateDiff('minute', wo.planned_start, wo.planned_end) AS planned_minutes,
    wo.actual_start                          AS actual_start,
    wo.actual_end                            AS actual_end,
    wo.updated_at                            AS updated_at
FROM wo
LEFT JOIN prod p ON wo.product_id = p.id
LEFT JOIN ln   l ON wo.line_id = l.id
LEFT JOIN ws   w ON wo.workshop_id = w.id
