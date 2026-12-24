{{ config(materialized='table', engine='ReplacingMergeTree(updated_at)', order_by='(stat_date, workshop_id)') }}

WITH i AS (
    SELECT * FROM {{ source('ods', 'ods_datahub_demo_inspection') }} FINAL
),
wo AS (
    SELECT id, workshop_id FROM {{ source('ods', 'ods_datahub_demo_work_order') }} FINAL
),
d AS (
    SELECT order_id, toDate(found_at) AS found_date, defect_qty
    FROM {{ source('ods', 'ods_datahub_demo_defect_record') }} FINAL
),
insp AS (
    SELECT
        toDate(i.inspected_at)      AS stat_date,
        wo.workshop_id              AS workshop_id,
        count()                     AS inspect_count,
        countIf(i.result = 'fail')  AS fail_count,
        sum(i.sample_qty)           AS sample_qty,
        sum(i.defect_qty)           AS defect_qty,
        countIf(i.sample_qty = 0)   AS invalid_sample_count
    FROM i
    LEFT JOIN wo ON i.order_id = wo.id
    GROUP BY stat_date, wo.workshop_id
),
def AS (
    SELECT
        d.found_date   AS stat_date,
        wo.workshop_id AS workshop_id,
        sum(d.defect_qty) AS defect_record_qty
    FROM d
    LEFT JOIN wo ON d.order_id = wo.id
    GROUP BY stat_date, wo.workshop_id
)
SELECT
    insp.stat_date                                        AS stat_date,
    insp.workshop_id                                      AS workshop_id,
    insp.inspect_count                                    AS inspect_count,
    insp.fail_count                                       AS fail_count,
    insp.sample_qty                                       AS sample_qty,
    insp.defect_qty                                       AS defect_qty,
    if(insp.sample_qty > 0, 1 - insp.defect_qty / insp.sample_qty, NULL) AS pass_rate,
    insp.invalid_sample_count                             AS invalid_sample_count,
    coalesce(def.defect_record_qty, 0)                    AS defect_record_qty,
    now()                                                 AS updated_at
FROM insp
LEFT JOIN def ON insp.stat_date = def.stat_date AND insp.workshop_id = def.workshop_id
