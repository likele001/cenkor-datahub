{{ config(materialized="table", engine="ReplacingMergeTree(updated_at)", order_by="(stat_date, sku_id, workshop_id)") }}

{% set include_mes = var("include_mes", false) %}

{% if include_mes %}
WITH wo AS (
    SELECT * FROM {{ ref("dwd_cenkor_mes_work_order") }} FINAL
),
s AS (
    SELECT * FROM {{ source("cenkor_mes", "ods_cenkor_mes_skus") }} FINAL
),
p AS (
    SELECT * FROM {{ source("cenkor_mes", "ods_cenkor_mes_product") }} FINAL
)
SELECT
    wo.planned_date                                   AS stat_date,
    toInt32(coalesce(wo.sku_id, 0))                   AS sku_id,
    any(toString(coalesce(s.code, '')))               AS model_code,
    any(toString(coalesce(s.name, '')))               AS model_name,
    any(toString(coalesce(s.color, '')))              AS model_color,
    any(toString(coalesce(s.spec, '')))               AS model_spec,
    wo.product_id                                     AS product_id,
    any(toString(coalesce(p.code, '')))               AS product_code,
    any(wo.product_name)                              AS product_name,
    wo.workshop_id                                    AS workshop_id,
    any(wo.workshop_name)                             AS workshop_name,
    count()                                           AS order_count,
    sum(wo.plan_qty)                                  AS plan_qty,
    sum(wo.finished_qty)                              AS finished_qty,
    sum(wo.defect_qty)                                AS defect_qty,
    if(sum(wo.finished_qty) > 0, sum(wo.defect_qty) / sum(wo.finished_qty), NULL) AS defect_rate,
    if(sum(wo.plan_qty) > 0, sum(wo.finished_qty) / sum(wo.plan_qty), NULL) AS completion_rate,
    now()                                             AS updated_at
FROM wo
LEFT JOIN s ON wo.sku_id = s.id
LEFT JOIN p ON wo.product_id = p.id
GROUP BY stat_date, sku_id, product_id, workshop_id
{% else %}
SELECT
    toDate(0) AS stat_date, toInt32(0) AS sku_id, '' AS model_code,
    '' AS model_name, '' AS model_color, '' AS model_spec,
    toInt32(0) AS product_id, '' AS product_code, '' AS product_name,
    toInt32(0) AS workshop_id, '' AS workshop_name,
    toUInt64(0) AS order_count, toInt64(0) AS plan_qty, toInt64(0) AS finished_qty,
    toInt64(0) AS defect_qty, CAST(NULL AS Nullable(Float64)) AS defect_rate,
    CAST(NULL AS Nullable(Float64)) AS completion_rate, now() AS updated_at
WHERE 0
{% endif %}
