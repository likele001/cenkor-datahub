{{ config(materialized='table', engine='ReplacingMergeTree(updated_at)', order_by='snapshot_id') }}

WITH ss AS (
    SELECT * FROM {{ source('ods', 'ods_datahub_demo_stock_snapshot') }} FINAL
),
p AS (
    SELECT * FROM {{ source('ods', 'ods_datahub_demo_product') }} FINAL
)
SELECT
    ss.id                             AS snapshot_id,
    ss.snapshot_date                  AS snapshot_date,
    ss.product_id                     AS product_id,
    p.product_name                    AS product_name,
    ss.warehouse_code                 AS warehouse_code,
    ss.on_hand_qty                    AS on_hand_qty,
    ss.on_hand_amount                 AS on_hand_amount,
    if(ss.on_hand_qty > 0, ss.on_hand_amount / ss.on_hand_qty, NULL) AS unit_cost,
    dateDiff('day', toDate(ss.last_move_at), ss.snapshot_date) AS age_days,
    if(dateDiff('day', toDate(ss.last_move_at), ss.snapshot_date) >= 60, 1, 0) AS is_slow_moving,
    ss.updated_at                     AS updated_at
FROM ss
LEFT JOIN p ON ss.product_id = p.id
