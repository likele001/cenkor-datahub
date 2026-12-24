{{ config(materialized='table', engine='ReplacingMergeTree(updated_at)', order_by='(stat_date, machine_id)') }}

WITH er AS (
    SELECT * FROM {{ source('ods', 'ods_datahub_demo_equipment_run') }} FINAL
),
m AS (
    SELECT id, machine_name, line_id FROM {{ source('ods', 'ods_datahub_demo_machine') }} FINAL
),
ef AS (
    SELECT machine_id, toDate(occurred_at) AS fault_date, sum(downtime_minutes) AS downtime_minutes
    FROM {{ source('ods', 'ods_datahub_demo_equipment_fault') }} FINAL
    GROUP BY machine_id, fault_date
),
pr AS (
    SELECT machine_id, toDate(reported_at) AS report_date,
           sumIf(good_qty, good_qty >= 0) AS good_qty_sum,
           sumIf(scrap_qty, good_qty >= 0) AS scrap_qty_sum
    FROM {{ source('ods', 'ods_datahub_demo_production_report') }} FINAL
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
