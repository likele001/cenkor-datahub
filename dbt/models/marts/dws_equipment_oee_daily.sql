{{ config(materialized="table", engine="ReplacingMergeTree(updated_at)", order_by="(stat_date, machine_id)") }}

{% set include_mes = var("include_mes", true) %}
{% set include_demo = var("include_demo", false) %}

{% if include_demo %}
WITH er AS (
    SELECT * FROM {{ source("ods", "ods_datahub_demo_equipment_run") }} FINAL
),
m AS (
    SELECT id, machine_name, line_id FROM {{ source("ods", "ods_datahub_demo_machine") }} FINAL
),
ef AS (
    SELECT machine_id, toDate(occurred_at) AS fault_date, sum(downtime_minutes) AS downtime_minutes
    FROM {{ source("ods", "ods_datahub_demo_equipment_fault") }} FINAL
    GROUP BY machine_id, fault_date
),
pr AS (
    SELECT machine_id, toDate(reported_at) AS report_date,
           sumIf(good_qty, good_qty >= 0) AS good_qty_sum,
           sumIf(scrap_qty, good_qty >= 0) AS scrap_qty_sum
    FROM {{ source("ods", "ods_datahub_demo_production_report") }} FINAL
    GROUP BY machine_id, report_date
),
runs AS (
    SELECT
        er.run_date            AS stat_date,
        er.machine_id          AS machine_id,
        any(m.machine_name)    AS machine_name,
        any(m.line_id)         AS line_id,
        sum(er.run_minutes)    AS run_minutes,
        sum(er.ideal_minutes)  AS ideal_minutes,
        sum(er.output_qty)     AS output_qty
    FROM er
    LEFT JOIN m ON er.machine_id = m.id
    GROUP BY er.run_date, er.machine_id
)
SELECT
    r.stat_date                                             AS stat_date,
    r.machine_id                                            AS machine_id,
    r.machine_name                                          AS machine_name,
    r.line_id                                               AS line_id,
    r.run_minutes                                           AS run_minutes,
    r.ideal_minutes                                         AS ideal_minutes,
    r.output_qty                                            AS output_qty,
    coalesce(f.downtime_minutes, 0)                         AS downtime_minutes,
    if(r.run_minutes + coalesce(f.downtime_minutes, 0) > 0,
       r.run_minutes / (r.run_minutes + coalesce(f.downtime_minutes, 0)), NULL) AS availability,
    if(r.ideal_minutes > 0, r.run_minutes / r.ideal_minutes, NULL) AS performance,
    if(coalesce(p.good_qty_sum, 0) + coalesce(p.scrap_qty_sum, 0) > 0,
       p.good_qty_sum / (p.good_qty_sum + p.scrap_qty_sum), 1.0)        AS quality,
    if(r.ideal_minutes > 0 AND r.run_minutes + coalesce(f.downtime_minutes, 0) > 0,
        (r.run_minutes / (r.run_minutes + coalesce(f.downtime_minutes, 0)))
        * (r.run_minutes / r.ideal_minutes)
        * (if(coalesce(p.good_qty_sum, 0) + coalesce(p.scrap_qty_sum, 0) > 0,
              p.good_qty_sum / (p.good_qty_sum + p.scrap_qty_sum), 1.0)),
        NULL)                                               AS oee,
    now()                                                   AS updated_at
FROM runs r
LEFT JOIN ef f ON r.machine_id = f.machine_id AND r.stat_date = f.fault_date
LEFT JOIN pr p ON r.machine_id = p.machine_id AND r.stat_date = p.report_date
{% elif include_mes %}
WITH pr AS (
    SELECT
        report_date                     AS stat_date,
        machine_id                      AS machine_id,
        any(machine_name)               AS machine_name,
        any(line_id)                    AS line_id,
        sum(good_qty + scrap_qty)       AS output_qty,
        sum(good_qty)                   AS good_qty_sum,
        sum(scrap_qty)                  AS scrap_qty_sum
    FROM {{ ref("dwd_cenkor_mes_production_report") }} FINAL
    GROUP BY report_date, machine_id
),
ef AS (
    SELECT
        stat_date,
        machine_id,
        sum(downtime_minutes)           AS downtime_minutes
    FROM {{ ref("dwd_cenkor_mes_equipment_downtime") }} FINAL
    GROUP BY stat_date, machine_id
)
SELECT
    pr.stat_date                                            AS stat_date,
    pr.machine_id                                           AS machine_id,
    pr.machine_name                                         AS machine_name,
    pr.line_id                                              AS line_id,
    toInt64(0)                                              AS run_minutes,
    toInt64(0)                                              AS ideal_minutes,
    pr.output_qty                                           AS output_qty,
    coalesce(ef.downtime_minutes, toInt64(0))               AS downtime_minutes,
    CAST(NULL AS Nullable(Float64))                         AS availability,
    CAST(NULL AS Nullable(Float64))                         AS performance,
    if(pr.output_qty > 0, pr.good_qty_sum / pr.output_qty, NULL) AS quality,
    CAST(NULL AS Nullable(Float64))                         AS oee,
    now()                                                   AS updated_at
FROM pr
LEFT JOIN ef ON pr.machine_id = ef.machine_id AND pr.stat_date = ef.stat_date
{% else %}
SELECT
    toDate(0) AS stat_date, toInt32(0) AS machine_id, '' AS machine_name,
    toInt32(0) AS line_id, toInt64(0) AS run_minutes, toInt64(0) AS ideal_minutes,
    toInt64(0) AS output_qty, toInt64(0) AS downtime_minutes,
    CAST(NULL AS Nullable(Float64)) AS availability,
    CAST(NULL AS Nullable(Float64)) AS performance,
    CAST(NULL AS Nullable(Float64)) AS quality,
    CAST(NULL AS Nullable(Float64)) AS oee,
    now() AS updated_at
WHERE 0
{% endif %}
