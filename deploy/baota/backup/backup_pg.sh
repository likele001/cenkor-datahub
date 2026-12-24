#!/usr/bin/env bash
# PostgreSQL 逻辑全量备份：pg_dump custom 格式（可直接 pg_restore）。
# 用法：bash deploy/baota/backup/backup_pg.sh
# 环境变量：BACKUP_ROOT（默认 /www/wwwroot/datahub/data/backups）、DB_URL（默认读 backend/.env）
set -euo pipefail

BACKUP_ROOT="${BACKUP_ROOT:-/www/wwwroot/datahub/data/backups}"
ENV_FILE="${ENV_FILE:-/www/wwwroot/datahub/backend/.env}"

DB_URL="${DB_URL:-}"
if [ -z "$DB_URL" ] && [ -f "$ENV_FILE" ]; then
  DB_URL="$(grep -E '^DB_URL=' "$ENV_FILE" | tail -n1 | cut -d= -f2-)"
fi
if [ -z "$DB_URL" ]; then
  echo "[backup_pg] FAIL: 未找到 DB_URL（可设置环境变量或检查 $ENV_FILE）" >&2
  exit 1
fi

PG_URL="${DB_URL/postgresql+psycopg:\/\//postgresql://}"
PG_URL="${PG_URL/postgresql+psycopg2:\/\//postgresql://}"
PG_URL="${PG_URL/postgresql+asyncpg:\/\//postgresql://}"

TS="$(date +%Y%m%d_%H%M%S)"
OUT_DIR="$BACKUP_ROOT/pg"
mkdir -p "$OUT_DIR"
OUT="$OUT_DIR/datahub_${TS}.dump"

pg_dump --format=custom --no-owner --no-privileges --dbname="$PG_URL" --file="$OUT"
pg_restore --list "$OUT" >/dev/null
SIZE="$(du -h "$OUT" | cut -f1)"
echo "[backup_pg] OK $OUT size=$SIZE"
