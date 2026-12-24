{{ config(materialized='table', engine='ReplacingMergeTree(updated_at)', order_by='stat_month') }}

WITH dl AS (
    SELECT * FROM {{ source('ods', 'ods_datahub_demo_delivery') }} FINAL
)
SELECT
    toStartOfMonth(dl.delivered_on)               AS stat_month,
    count()                                       AS delivery_count,
    countIf(dl.delay_days = 0)                    AS ontime_count,
    countIf(dl.delay_days > 0)                    AS delay_count,
    if(count() > 0, countIf(dl.delay_days = 0) / count(), NULL) AS ontime_rate,
    avg(dl.delay_days)                            AS avg_delay_days,
    sum(dl.qty)                                   AS delivery_qty,
    now()                                         AS updated_at
FROM dl
GROUP BY stat_month
