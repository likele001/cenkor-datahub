-- Cenkor DataHub · ClickHouse 初始化（对应设计文档 03 篇 6.1 / 6.2）
-- 用法：clickhouse-client --port 9110 --multiquery < deploy/shared/ch_init.sql
-- 说明：账号与授权见 03 篇 6.5，密码由部署脚本注入，不在本文件写死。

-- ---------- 6.1 四层建库 ----------
CREATE DATABASE IF NOT EXISTS datahub_ods;
CREATE DATABASE IF NOT EXISTS datahub_dwd;
CREATE DATABASE IF NOT EXISTS datahub_dws;
CREATE DATABASE IF NOT EXISTS datahub_ads;

-- ---------- 6.2 ODS 约定示例表 ----------
-- 命名：ods_{source_key}_{source_table}；元数据三列 _batch_id/_source_table/_ingested_at 为强制约定。
CREATE TABLE IF NOT EXISTS datahub_ods.ods_cenkor_mes_work_order
(
    id              Int64,
    order_no        String,
    product_code    String,
    workshop_code   String,
    line_code       String,
    plan_qty        Decimal(18, 4),
    finished_qty    Decimal(18, 4),
    status          String,
    planned_start   Nullable(DateTime),
    planned_end     Nullable(DateTime),
    updated_at      DateTime,
    -- 抽取元数据（所有 ODS 表必须一致）
    _batch_id       String,
    _source_table   String,
    _ingested_at    DateTime DEFAULT now()
)
ENGINE = ReplacingMergeTree(updated_at)
PARTITION BY toYYYYMM(updated_at)
ORDER BY (workshop_code, order_no, id)
TTL updated_at + INTERVAL 12 MONTH
SETTINGS index_granularity = 8192;
