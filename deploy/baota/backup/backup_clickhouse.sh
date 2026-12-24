#!/usr/bin/env bash
# ClickHouse 全库备份：BACKUP DATABASE ... TO File(zip)，覆盖 datahub_ods/dwd/dws/ads。
# 依赖 clickhouse-client 与配置 backups.allowed_path=backups；备份文件先落 ClickHouse 数据目录再移入 BACKUP_ROOT。
set -euo pipefail

BACKUP_ROOT="${BACKUP_ROOT:-/www/wwwroot/datahub/data/backups}"
ENV_FILE="${ENV_FILE:-/www/wwwroot/datahub/backend/.env}"
CH_TMP_DIR="${CH_TMP_DIR:-/var/lib/clickhouse/backups}"
DBS="${CH_BACKUP_DBS:-datahub_ods datahub_dwd datahub_dws datahub_ads}"

# .env 含未加引号的空格值（如 APP_NAME=Cenkor DataHub），不能直接 source，逐行解析 KEY=VALUE
env_val() {
  local key="$1" default="${2:-}" value=""
  if [ -f "$ENV_FILE" ]; then
    value="$(grep -E "^${key}=" "$ENV_FILE" | tail -n1 | cut -d= -f2-)"
  fi
  if [ -z "$value" ]; then value="$default"; fi
  printf '%s' "$value"
}

CH_HOST="${CLICKHOUSE_HOST:-$(env_val CLICKHOUSE_HOST 127.0.0.1)}"
CH_PORT="${CLICKHOUSE_PORT:-$(env_val CLICKHOUSE_PORT 9110)}"
CH_USER="${CLICKHOUSE_USER:-$(env_val CLICKHOUSE_USER default)}"
CH_PASSWORD="${CLICKHOUSE_PASSWORD:-$(env_val CLICKHOUSE_PASSWORD '')}"

ch() {
  clickhouse-client --host "$CH_HOST" --port "$CH_PORT" --user "$CH_USER" --password "$CH_PASSWORD" -q "$1"
}

TS="$(date +%Y%m%d_%H%M%S)"
OUT_DIR="$BACKUP_ROOT/clickhouse"
mkdir -p "$OUT_DIR" "$CH_TMP_DIR"

backed=0
for db in $DBS; do
  exists="$(ch "SELECT count() FROM system.databases WHERE name = '$db'")"
  if [ "$exists" != "1" ]; then
    echo "[backup_clickhouse] skip missing database $db"
    continue
  fi
  tmp="$CH_TMP_DIR/datahub_${db}_${TS}.zip"
  rm -f "$tmp"
  ch "BACKUP DATABASE $db TO File('$tmp')"
  if [ ! -f "$tmp" ]; then
    echo "[backup_clickhouse] FAIL: $db 未生成备份文件 $tmp" >&2
    exit 1
  fi
  mv "$tmp" "$OUT_DIR/"
  echo "[backup_clickhouse] OK $OUT_DIR/datahub_${db}_${TS}.zip size=$(du -h "$OUT_DIR/datahub_${db}_${TS}.zip" | cut -f1)"
  backed=$((backed + 1))
done

if [ "$backed" -eq 0 ]; then
  echo "[backup_clickhouse] WARN: 没有可备份的 ClickHouse 库（$DBS）"
fi
echo "[backup_clickhouse] DONE databases=$backed"
