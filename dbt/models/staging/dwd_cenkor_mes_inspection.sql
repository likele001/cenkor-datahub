{{ config(
    enabled=var('include_mes', false),
    materialized='table', engine='ReplacingMergeTree(updated_at)', order_by='inspect_id') }}

-- 真实 cenkor_mes 质检单明细：qty/sample_qty/reject_qty 口径，车间取关联工序车间。

WITH i AS (
    SELECT * FROM {{ source('cenkor_mes', 'ods_cenkor_mes_inspection_order') }} FINAL
),
p AS (
    SELECT * FROM {{ source('cenkor_mes', 'ods_cenkor_mes_process') }} FINAL
),
base AS (
    SELECT
        toInt64(coalesce(i.id, 0))                  AS inspect_id,
        toString(coalesce(i.code, ''))              AS inspect_no,
        toInt64(coalesce(i.source_id, 0))           AS order_id,
        toString(coalesce(i.source_type, ''))        AS source_type,
        toString(coalesce(i.inspection_type, ''))    AS inspect_type,
        toInt32(coalesce(i.qty, 0))                 AS inspect_qty,
        toInt32(coalesce(i.sample_qty, 0))          AS sample_qty,
        toInt32(coalesce(i.accept_qty, 0))          AS accept_qty,
        toInt32(coalesce(i.reject_qty, 0))          AS defect_qty,
        toString(coalesce(nullIf(p.workshop, ''), '未分车间')) AS workshop_name,
        toString(coalesce(nullIf(i.conclusion, ''), i.status, '')) AS result,
        toString(coalesce(i.status, ''))            AS status,
        toDate(coalesce(i.inspected_at, i.created_at, toDateTime(0))) AS inspect_date,
        coalesce(i.inspected_at, i.created_at, toDateTime(0)) AS inspected_at,
        toInt32(coalesce(i.inspector_id, 0))        AS inspector_id,
        coalesce(i.updated_at, i.created_at, toDateTime(0)) AS updated_at
    FROM i
    LEFT JOIN p ON i.process_id = p.id
)
SELECT
    inspect_id,
    inspect_no,
    order_id,
    source_type,
    inspect_type,
    toInt32(900000 + (cityHash64(workshop_name) % 90000)) AS workshop_id,
    workshop_name,
    toInt32(900000 + (cityHash64(workshop_name) % 90000)) AS line_id,
    workshop_name AS line_name,
    inspect_qty,
    sample_qty,
    accept_qty,
    defect_qty,
    if(sample_qty > 0, defect_qty / sample_qty, NULL) AS defect_rate,
    if(sample_qty = 0, 1, 0) AS is_invalid_sample,
    result,
    status,
    inspect_date,
    inspected_at,
    inspector_id,
    updated_at
FROM base
