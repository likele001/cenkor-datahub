{{ config(materialized="table", engine="ReplacingMergeTree(updated_at)", order_by="(stat_date, process_id, workshop_id)") }}

{% set include_mes = var("include_mes", false) %}

{% if include_mes %}
WITH r AS (
    SELECT * FROM {{ ref("dwd_cenkor_mes_production_report") }} FINAL
),
t AS (
    SELECT * FROM {{ source("cenkor_mes", "ods_cenkor_mes_task") }} FINAL
),
p AS (
    SELECT * FROM {{ source("cenkor_mes", "ods_cenkor_mes_process") }} FINAL
)
SELECT
    r.report_date                              AS stat_date,
    toInt32(coalesce(t.process_id, 0))         AS process_id,
    any(toString(coalesce(p.code, '')))        AS process_code,
    any(toString(coalesce(p.name, '')))        AS process_name,
    r.workshop_id                              AS workshop_id,
    any(r.workshop_name)                       AS workshop_name,
    count()                                    AS report_count,
    sum(r.good_qty)                            AS finished_qty,
    sum(r.scrap_qty)                           AS defect_qty,
    if(sum(r.good_qty) + sum(r.scrap_qty) > 0,
       sum(r.scrap_qty) / (sum(r.good_qty) + sum(r.scrap_qty)), NULL) AS defect_rate,
    now()                                      AS updated_at
FROM r
LEFT JOIN t ON r.task_id = t.id
LEFT JOIN p ON t.process_id = p.id
WHERE r.status = 'qc_approved'
GROUP BY stat_date, process_id, workshop_id
{% else %}
SELECT
    toDate(0) AS stat_date, toInt32(0) AS process_id, '' AS process_code,
    '' AS process_name, toInt32(0) AS workshop_id, '' AS workshop_name,
    toUInt64(0) AS report_count, toInt64(0) AS finished_qty, toInt64(0) AS defect_qty,
    CAST(NULL AS Nullable(Float64)) AS defect_rate, now() AS updated_at
WHERE 0
{% endif %}
