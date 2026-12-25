{{ config(
    enabled=var('include_mes', false),
    materialized='table', engine='ReplacingMergeTree(updated_at)', order_by='snapshot_id') }}

-- 真实 cenkor_mes 库存明细（stocks 按 仓库×SKU 最新余额快照）。

WITH s AS (
    SELECT * FROM {{ source('cenkor_mes', 'ods_cenkor_mes_stock') }} FINAL
),
w AS (
    SELECT * FROM {{ source('cenkor_mes', 'ods_cenkor_mes_warehouse') }} FINAL
)
SELECT
    toInt64(coalesce(s.id, 0))                   AS snapshot_id,
    toDate(coalesce(s.updated_at, s.created_at, toDateTime(0))) AS snapshot_date,
    toInt32(coalesce(s.sku_id, 0))               AS sku_id,
    toInt32(coalesce(s.warehouse_id, 0))         AS warehouse_id,
    toString(coalesce(w.code, ''))               AS warehouse_code,
    toString(coalesce(w.name, ''))               AS warehouse_name,
    toInt32(coalesce(s.qty, 0))                  AS on_hand_qty,
    toInt64(dateDiff('day', toDate(coalesce(s.created_at, toDateTime(0))), today())) AS age_days,
    coalesce(s.updated_at, s.created_at, toDateTime(0)) AS updated_at
FROM s
LEFT JOIN w ON s.warehouse_id = w.id
