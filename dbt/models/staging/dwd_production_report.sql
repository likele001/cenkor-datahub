{{ config(materialized='table', engine='ReplacingMergeTree(updated_at)', order_by='report_id') }}

WITH pr AS (
    SELECT * FROM {{ source('ods', 'ods_datahub_demo_production_report') }} FINAL
),
m AS (
    SELECT * FROM {{ source('ods', 'ods_datahub_demo_machine') }} FINAL
)
SELECT
    pr.id                        AS report_id,
    pr.report_no                 AS report_no,
    pr.order_id                  AS order_id,
    pr.machine_id                AS machine_id,
    m.machine_name               AS machine_name,
    pr.employee_id               AS employee_id,
    pr.shift                     AS shift,
    pr.good_qty                  AS good_qty,
    pr.scrap_qty                 AS scrap_qty,
    pr.run_minutes               AS run_minutes,
    toDate(pr.reported_at)       AS report_date,
    pr.reported_at               AS reported_at,
    if(pr.good_qty < 0, 1, 0)    AS is_invalid_qty,
    pr.good_qty + pr.scrap_qty   AS total_qty,
    pr.updated_at                AS updated_at
FROM pr
LEFT JOIN m ON pr.machine_id = m.id
