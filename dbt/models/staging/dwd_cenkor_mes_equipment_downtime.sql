{{ config(
    enabled=var('include_mes', false),
    materialized='table', engine='ReplacingMergeTree(updated_at)', order_by='downtime_id') }}

-- 真实 cenkor_mes 设备停机明细（设备运行效能补充源）。

WITH d AS (
    SELECT * FROM {{ source('cenkor_mes', 'ods_cenkor_mes_equipment_downtime') }} FINAL
),
e AS (
    SELECT * FROM {{ source('cenkor_mes', 'ods_cenkor_mes_equipment') }} FINAL
),
base AS (
    SELECT
        toInt64(coalesce(d.id, 0))                 AS downtime_id,
        toString(coalesce(d.code, ''))             AS code,
        toInt32(coalesce(d.equipment_id, 0))        AS machine_id,
        toString(coalesce(e.name, ''))              AS machine_name,
        toString(coalesce(e.code, ''))              AS machine_code,
        toString(coalesce(nullIf(e.workshop, ''), '未分车间')) AS workshop_name,
        toInt64(coalesce(d.task_id, 0))             AS task_id,
        toString(coalesce(d.reason_code, ''))        AS reason_code,
        toString(coalesce(d.status, ''))            AS status,
        coalesce(d.started_at, d.created_at, toDateTime(0)) AS started_at,
        d.ended_at                                 AS ended_at,
        toInt64(coalesce(d.duration_minutes, if(d.ended_at IS NULL, 0, dateDiff('minute', d.started_at, d.ended_at)))) AS downtime_minutes,
        toDate(coalesce(d.started_at, d.created_at, toDateTime(0))) AS stat_date,
        coalesce(d.updated_at, d.created_at, toDateTime(0)) AS updated_at
    FROM d
    LEFT JOIN e ON d.equipment_id = e.id
)
SELECT
    downtime_id,
    code,
    machine_id,
    machine_name,
    machine_code,
    toInt32(900000 + (cityHash64(workshop_name) % 90000)) AS workshop_id,
    workshop_name,
    toInt32(900000 + (cityHash64(workshop_name) % 90000)) AS line_id,
    workshop_name AS line_name,
    task_id,
    reason_code,
    status,
    started_at,
    ended_at,
    downtime_minutes,
    stat_date,
    updated_at
FROM base
