{{ config(materialized='table', engine='ReplacingMergeTree(updated_at)', order_by='(stat_date, line_id)') }}

{% set include_mes = var('include_mes', false) %}

WITH wo AS (
    SELECT * FROM {{ ref('dwd_work_order') }} FINAL
),
demo_agg AS (
    SELECT
        wo.planned_date                   AS stat_date,
        wo.line_id                        AS line_id,
        any(wo.line_name)                 AS line_name,
        wo.workshop_id                    AS workshop_id,
        any(wo.workshop_name)             AS workshop_name,
        count()                           AS order_count,
        sum(wo.plan_qty)                  AS plan_qty,
        sum(wo.finished_qty)              AS finished_qty,
        sum(wo.defect_qty)                AS defect_qty,
        if(sum(wo.finished_qty) > 0, sum(wo.defect_qty) / sum(wo.finished_qty), NULL) AS defect_rate,
        if(sum(wo.plan_qty) > 0, sum(wo.finished_qty) / sum(wo.plan_qty), NULL) AS completion_rate,
        now()                             AS updated_at
    FROM wo
    GROUP BY stat_date, line_id, workshop_id
)
{% if include_mes %},
mes_agg AS (
    -- 真实 cenkor_mes 产量：按报工日期×车间汇总 qc_approved 报工 good_qty（与 MES 首页口径一致）
    -- line_id/workshop_id 落在 900000+ 命名空间，与 demo 的 1~20 隔离
    SELECT
        r.report_date                     AS stat_date,
        toInt32(r.line_id)                AS line_id,
        any(r.line_name)                  AS line_name,
        toInt32(r.workshop_id)            AS workshop_id,
        any(r.workshop_name)              AS workshop_name,
        toUInt64(uniqExact(r.order_id))   AS order_count,
        toInt64(0)                        AS plan_qty,
        toInt64(sum(r.good_qty))          AS finished_qty,
        toInt64(sum(r.scrap_qty))         AS defect_qty,
        if(sum(r.good_qty) > 0, sum(r.scrap_qty) / sum(r.good_qty), NULL) AS defect_rate,
        CAST(NULL AS Nullable(Float64)) AS completion_rate,
        now()                             AS updated_at
    FROM {{ ref('dwd_cenkor_mes_production_report') }} AS r FINAL
    WHERE r.status = 'qc_approved'
    GROUP BY stat_date, r.line_id, r.workshop_id
)
{% endif %}
SELECT * FROM demo_agg
{% if include_mes %}
UNION ALL
SELECT * FROM mes_agg
{% endif %}
