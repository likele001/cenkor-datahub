#!/usr/bin/env bash
# 在已部署 ClickHouse 副本的目标环境验证集群与复制写入（C-13）。
# 用法：CH_PASSWORD='***' bash deploy/ha/clickhouse/verify_cluster.sh
# 环境变量：CH_HOST(127.0.0.1) CH_PORT(9110) CH_USER(datahub) CH_PASSWORD CH_CLUSTER(datahub)
set -euo pipefail

CH_HOST="${CH_HOST:-127.0.0.1}"
CH_PORT="${CH_PORT:-9110}"
CH_USER="${CH_USER:-datahub}"
CH_PASSWORD="${CH_PASSWORD:?请设置 CH_PASSWORD}"
CH_CLUSTER="${CH_CLUSTER:-datahub}"

ch() {
  clickhouse-client --host "$CH_HOST" --port "$CH_PORT" --user "$CH_USER" --password "$CH_PASSWORD" -q "$1"
}

ROWS="$(ch "SELECT count() FROM system.clusters WHERE cluster = '$CH_CLUSTER'")"
if [ "$ROWS" -lt 2 ]; then
  echo "[ch_verify] FAIL: 集群 $CH_CLUSTER 节点数=$ROWS（至少需要 2 个副本）" >&2
  exit 1
fi
echo "[ch_verify] PASS cluster=$CH_CLUSTER nodes=$ROWS"

ch "CREATE DATABASE IF NOT EXISTS datahub_ods ON CLUSTER $CH_CLUSTER"
ch "CREATE TABLE IF NOT EXISTS datahub_ods.ha_probe ON CLUSTER $CH_CLUSTER (id UInt64, ts DateTime DEFAULT now()) ENGINE = ReplicatedMergeTree('/clickhouse/tables/{shard}/datahub_ods/ha_probe', '{replica}') ORDER BY id"
ch "INSERT INTO datahub_ods.ha_probe (id) VALUES (1)"
sleep 2

REPLICA_ROWS="$(ch "SELECT count() FROM clusterAllReplicas('$CH_CLUSTER', datahub_ods.ha_probe)")"
if [ "$REPLICA_ROWS" -lt "$ROWS" ]; then
  echo "[ch_verify] FAIL: 各副本行数合计=$REPLICA_ROWS（期望 >= $ROWS）" >&2
  exit 1
fi
echo "[ch_verify] PASS replicated insert rows=$REPLICA_ROWS"

BAD="$(ch "SELECT count() FROM system.replicas WHERE database = 'datahub_ods' AND table = 'ha_probe' AND (is_readonly = 1 OR absolute_delay > 60)")"
if [ "$BAD" != "0" ]; then
  echo "[ch_verify] FAIL: 存在只读或延迟超 60s 的副本" >&2
  exit 1
fi
echo "[ch_verify] PASS replicas healthy (no readonly, delay <= 60s)"

ch "DROP TABLE IF EXISTS datahub_ods.ha_probe ON CLUSTER $CH_CLUSTER SYNC"
echo "[ch_verify] ALL PASS"
