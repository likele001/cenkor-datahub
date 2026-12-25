#!/usr/bin/env bash
# 统一备份入口：PG + ClickHouse + MinIO 依次执行，并按 RETENTION_DAYS 清理过期文件。
# 由 systemd timer（datahub-backup.timer）每天 03:30 触发。
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export BACKUP_ROOT="${BACKUP_ROOT:-/www/wwwroot/datahub/data/backups}"
export RETENTION_DAYS="${RETENTION_DAYS:-7}"
export ENV_FILE="${ENV_FILE:-/www/wwwroot/datahub/backend/.env}"

umask 027
mkdir -p "$BACKUP_ROOT"/pg "$BACKUP_ROOT"/clickhouse "$BACKUP_ROOT"/minio

status=0
run_one() {
  local name="$1"
  echo "[$(date '+%F %T')] >>> $name"
  if bash "$SCRIPT_DIR/$name"; then
    echo "[$(date '+%F %T')] <<< $name OK"
  else
    echo "[$(date '+%F %T')] <<< $name FAIL" >&2
    status=1
  fi
}

run_one backup_pg.sh
run_one backup_clickhouse.sh
run_one backup_minio.sh

if [ "$RETENTION_DAYS" -gt 0 ] 2>/dev/null; then
  find "$BACKUP_ROOT" -type f -mtime +"$RETENTION_DAYS" -delete 2>/dev/null || true
fi

# 异地备份：未启用时脚本内部直接跳过，不影响本机备份
run_one backup_offsite.sh

if [ "$(id -u)" = "0" ] && id www >/dev/null 2>&1; then
  chown -R www:www "$BACKUP_ROOT" 2>/dev/null || true
fi

TOTAL="$(du -sh "$BACKUP_ROOT" 2>/dev/null | cut -f1 || echo '?')"
echo "[$(date '+%F %T')] backup_all DONE status=$status root=$BACKUP_ROOT total=$TOTAL"
exit "$status"
