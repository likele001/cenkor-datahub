{{ config(materialized='table', engine='ReplacingMergeTree(updated_at)', order_by='run_id') }}

WITH er AS (
    SELECT * FROM {{ source('ods', 'ods_datahub_demo_equipment_run') }} FINAL
),
m AS (
    SELECT * FROM {{ source('ods', 'ods_datahub_demo_machine') }} FINAL
)
SELECT
    er.id           AS run_id,
    er.machine_id   AS machine_id,
    m.machine_name  AS machine_name,
    m.line_id       AS line_id,
    m.machine_type  AS machine_type,
    er.run_date     AS run_date,
    er.start_at     AS start_at,
    er.end_at       AS end_at,
    er.run_minutes  AS run_minutes,
    er.ideal_minutes AS ideal_minutes,
    er.output_qty   AS output_qty,
    if(er.ideal_minutes > 0, er.run_minutes / er.ideal_minutes, NULL) AS performance_rate,
    er.updated_at   AS updated_at
FROM er
LEFT JOIN m ON er.machine_id = m.id
