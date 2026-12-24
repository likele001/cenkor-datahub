{{ config(materialized='table', engine='ReplacingMergeTree(updated_at)', order_by='(stat_date, machine_id)') }}

WITH er AS (
    SELECT * FROM {{ source('ods', 'ods_datahub_demo_equipment_run') }} FINAL
),
m AS (
    SELECT id, machine_name, line_id FROM {{ source('ods', 'ods_datahub_demo_machine') }} FINAL
),
runs AS (
    SELECT
        er.run_date            AS stat_date,
        er.machine_id          AS machine_id,
        any(m.machine_name)    AS machine_name,
        any(m.line_id)         AS line_id,
        sum(er.run_minutes)    AS run_minutes,
        sum(er.output_qty)     AS output_qty
    FROM er
    LEFT JOIN m ON er.machine_id = m.id
    GROUP BY er.run_date, er.machine_id
)
SELECT
    r.stat_date                                              AS stat_date,
    r.machine_id                                             AS machine_id,
    r.machine_name                                           AS machine_name,
    r.line_id                                                AS line_id,
    r.run_minutes                                            AS run_minutes,
    round(r.run_minutes / 60.0 * 12.5, 4)                    AS energy_kwh,
    if(r.output_qty > 0, round((r.run_minutes / 60.0 * 12.5) / r.output_qty, 4), NULL) AS energy_per_unit,
    now()                                                    AS updated_at
FROM runs r
