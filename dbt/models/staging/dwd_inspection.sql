{{ config(materialized='table', engine='ReplacingMergeTree(updated_at)', order_by='inspect_id') }}

WITH i AS (
    SELECT * FROM {{ source('ods', 'ods_datahub_demo_inspection') }} FINAL
),
wo AS (
    SELECT * FROM {{ source('ods', 'ods_datahub_demo_work_order') }} FINAL
)
SELECT
    i.id                                     AS inspect_id,
    i.inspect_no                             AS inspect_no,
    i.order_id                               AS order_id,
    wo.workshop_id                           AS workshop_id,
    wo.line_id                               AS line_id,
    i.inspect_type                           AS inspect_type,
    i.sample_qty                             AS sample_qty,
    i.defect_qty                             AS defect_qty,
    if(i.sample_qty > 0, i.defect_qty / i.sample_qty, NULL) AS defect_rate,
    if(i.sample_qty = 0, 1, 0)               AS is_invalid_sample,
    i.result                                 AS result,
    toDate(i.inspected_at)                   AS inspect_date,
    i.inspected_at                           AS inspected_at,
    i.inspector_id                           AS inspector_id,
    i.updated_at                             AS updated_at
FROM i
LEFT JOIN wo ON i.order_id = wo.id
