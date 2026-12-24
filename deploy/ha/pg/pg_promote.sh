#!/usr/bin/env bash
# 备库提升为主库（故障切换）：pg_ctl promote + 校验可写；可选同步更新 backend/.env 的 DB_URL 端口。
# 用法：sudo bash pg_promote.sh
# 环境变量：REPLICA_DATA_DIR（必填）、REPLICA_PORT（默认 5433）、
#           UPDATE_ENV（默认 0；设为 1 时把 ENV_FILE 的 DB_URL 端口改为 REPLICA_PORT）、
#           ENV_FILE（默认 /www/wwwroot/datahub/backend/.env）、RESTART_CMD（可选，如 systemctl restart datahub-api）
set -euo pipefail

PG_BIN="${PG_BIN:-$(ls -d /usr/lib/postgresql/*/bin 2>/dev/null | sort -V | tail -1)}"
REPLICA_DATA_DIR="${REPLICA_DATA_DIR:?请设置 REPLICA_DATA_DIR}"
REPLICA_PORT="${REPLICA_PORT:-5433}"
UPDATE_ENV="${UPDATE_ENV:-0}"
ENV_FILE="${ENV_FILE:-/www/wwwroot/datahub/backend/.env}"
RESTART_CMD="${RESTART_CMD:-}"
PG_OS_USER="${PG_OS_USER:-postgres}"

if [ "$(id -u)" != "0" ]; then
  echo "[pg_promote] 需要 root 运行（内部 sudo -u $PG_OS_USER）" >&2
  exit 1
fi

if [ ! -f "$REPLICA_DATA_DIR/PG_VERSION" ]; then
  echo "[pg_promote] FAIL: 未找到备库数据目录 $REPLICA_DATA_DIR" >&2
  exit 1
fi

sudo -u "$PG_OS_USER" "$PG_BIN/pg_ctl" -D "$REPLICA_DATA_DIR" promote
for _ in $(seq 1 30); do
  if "$PG_BIN/pg_isready" -h 127.0.0.1 -p "$REPLICA_PORT" >/dev/null 2>&1; then break; fi
  sleep 1
done

IN_RECOVERY="$(sudo -u "$PG_OS_USER" "$PG_BIN/psql" -h 127.0.0.1 -p "$REPLICA_PORT" -d postgres -tAc 'SELECT pg_is_in_recovery()')"
if [ "$IN_RECOVERY" != "f" ]; then
  echo "[pg_promote] FAIL: 备库仍处于恢复状态（pg_is_in_recovery=$IN_RECOVERY）" >&2
  exit 1
fi

if [ "$UPDATE_ENV" = "1" ]; then
  if [ ! -f "$ENV_FILE" ]; then
    echo "[pg_promote] FAIL: 未找到 $ENV_FILE" >&2
    exit 1
  fi
  cp -a "$ENV_FILE" "$ENV_FILE.bak.$(date +%Y%m%d_%H%M%S)"
  OLD_LINE="$(grep -E '^DB_URL=' "$ENV_FILE" | tail -n1)"
  NEW_LINE="$(printf '%s' "$OLD_LINE" | sed -E "s#(127\.0\.0\.1|localhost|postgres):[0-9]+/#\1:${REPLICA_PORT}/#")"
  if [ "$OLD_LINE" = "$NEW_LINE" ]; then
    echo "[pg_promote] WARN: DB_URL 未发生变化，请人工确认：$OLD_LINE" >&2
  else
    python3 - "$ENV_FILE" "$OLD_LINE" "$NEW_LINE" <<'PY'
import sys
path, old, new = sys.argv[1:4]
text = open(path, encoding="utf-8").read()
if old not in text:
    raise SystemExit("[pg_promote] FAIL: .env 中未找到原 DB_URL 行")
open(path, "w", encoding="utf-8").write(text.replace(old, new, 1))
PY
    echo "[pg_promote] 已更新 $ENV_FILE DB_URL -> 端口 $REPLICA_PORT"
  fi
  if [ -n "$RESTART_CMD" ]; then
    bash -c "$RESTART_CMD"
    echo "[pg_promote] 已执行重启命令：$RESTART_CMD"
  fi
fi

echo "[pg_promote] OK promoted port=$REPLICA_PORT in_recovery=$IN_RECOVERY"
