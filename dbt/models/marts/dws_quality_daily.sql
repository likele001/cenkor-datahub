{{ config(materialized="table", engine="ReplacingMergeTree(updated_at)", order_by="(stat_date, workshop_id)") }}

{% set include_mes = var("include_mes", true) %}
{% set include_demo = var("include_demo", false) %}

{% if include_demo %}
WITH i AS (
    SELECT * FROM {{ source("ods", "ods_datahub_demo_inspection") }} FINAL
),
wo AS (
    SELECT id, workshop_id FROM {{ source("ods", "ods_datahub_demo_work_order") }} FINAL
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
)
SELECT
    insp.stat_date                                        AS stat_date,
    insp.workshop_id                                      AS workshop_id,
    insp.inspect_count                                    AS inspect_count,
    insp.fail_count                                       AS fail_count,
    insp.sample_qty                                       AS sample_qty,
    insp.defect_qty                                       AS defect_qty,
    if(insp.sample_qty > 0, (1 - insp.defect_qty / insp.sample_qty) * 100, NULL) AS pass_rate,
    insp.invalid_sample_count                             AS invalid_sample_count,
    insp.defect_qty                                       AS defect_record_qty,
    now()                                                 AS updated_at
FROM insp
{% elif include_mes %}
WITH i AS (
    SELECT * FROM {{ ref("dwd_cenkor_mes_inspection") }} FINAL
)
SELECT
    i.inspect_date                                        AS stat_date,
    i.workshop_id                                         AS workshop_id,
    count()                                               AS inspect_count,
    countIf(i.status = 'failed')                          AS fail_count,
    sum(i.sample_qty)                                     AS sample_qty,
    sum(i.defect_qty)                                     AS defect_qty,
    if(sum(i.sample_qty) > 0, (1 - sum(i.defect_qty) / sum(i.sample_qty)) * 100, NULL) AS pass_rate,
    sum(i.is_invalid_sample)                              AS invalid_sample_count,
    sum(i.defect_qty)                                     AS defect_record_qty,
    now()                                                 AS updated_at
FROM i
GROUP BY stat_date, workshop_id
{% else %}
SELECT
    toDate(0) AS stat_date, toInt32(0) AS workshop_id,
    toUInt64(0) AS inspect_count, toUInt64(0) AS fail_count,
    toInt64(0) AS sample_qty, toInt64(0) AS defect_qty,
    CAST(NULL AS Nullable(Float64)) AS pass_rate, toInt64(0) AS invalid_sample_count,
    toInt64(0) AS defect_record_qty, now() AS updated_at
WHERE 0
{% endif %}
