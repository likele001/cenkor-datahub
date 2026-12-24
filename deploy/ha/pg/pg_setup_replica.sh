#!/usr/bin/env bash
# 用 pg_basebackup 从主库拉取全量并启动流复制备库（热备，只读）。
# 用法：sudo bash pg_setup_replica.sh
# 环境变量：PRIMARY_HOST（默认 127.0.0.1）、PRIMARY_PORT（默认 5432）、
#           REPL_USER（默认 replicator）、REPL_PASSWORD（必填）、
#           REPLICA_DATA_DIR（必填，如 /www/datahub-ha/pg-replica）、REPLICA_PORT（默认 5433）
set -euo pipefail

PG_BIN="${PG_BIN:-$(ls -d /usr/lib/postgresql/*/bin 2>/dev/null | sort -V | tail -1)}"
PRIMARY_HOST="${PRIMARY_HOST:-127.0.0.1}"
PRIMARY_PORT="${PRIMARY_PORT:-5432}"
REPL_USER="${REPL_USER:-replicator}"
REPL_PASSWORD="${REPL_PASSWORD:?请设置 REPL_PASSWORD}"
REPLICA_DATA_DIR="${REPLICA_DATA_DIR:?请设置 REPLICA_DATA_DIR}"
REPLICA_PORT="${REPLICA_PORT:-5433}"
REPL_SLOT="${REPL_SLOT:-datahub_replica_${REPLICA_PORT}}"
PG_OS_USER="${PG_OS_USER:-postgres}"

if [ "$(id -u)" != "0" ]; then
  echo "[pg_setup_replica] 需要 root 运行（内部 sudo -u $PG_OS_USER）" >&2
  exit 1
fi
if [ -f "$REPLICA_DATA_DIR/PG_VERSION" ]; then
  echo "[pg_setup_replica] FAIL: $REPLICA_DATA_DIR 已存在，请先确认或清理" >&2
  exit 1
fi

mkdir -p "$REPLICA_DATA_DIR"
chown -R "$PG_OS_USER":"$PG_OS_USER" "$REPLICA_DATA_DIR"
chmod 700 "$REPLICA_DATA_DIR"

sudo -u "$PG_OS_USER" env PGPASSWORD="$REPL_PASSWORD" "$PG_BIN/pg_basebackup" \
  -h "$PRIMARY_HOST" -p "$PRIMARY_PORT" -U "$REPL_USER" \
  -D "$REPLICA_DATA_DIR" -Fp -Xs -P -R -C -S "$REPL_SLOT"

cat >> "$REPLICA_DATA_DIR/postgresql.auto.conf" <<EOF
port = $REPLICA_PORT
hot_standby = on
listen_addresses = '127.0.0.1'
EOF

sudo -u "$PG_OS_USER" "$PG_BIN/pg_ctl" -D "$REPLICA_DATA_DIR" -l "$REPLICA_DATA_DIR/replica.log" start
for _ in $(seq 1 30); do
  if "$PG_BIN/pg_isready" -h 127.0.0.1 -p "$REPLICA_PORT" >/dev/null 2>&1; then break; fi
  sleep 1
done

IN_RECOVERY="$(sudo -u "$PG_OS_USER" "$PG_BIN/psql" -h 127.0.0.1 -p "$REPLICA_PORT" -d postgres -tAc 'SELECT pg_is_in_recovery()')"
if [ "$IN_RECOVERY" != "t" ]; then
  echo "[pg_setup_replica] FAIL: 备库未处于恢复状态（pg_is_in_recovery=$IN_RECOVERY）" >&2
  exit 1
fi
echo "[pg_setup_replica] OK replica=$REPLICA_DATA_DIR port=$REPLICA_PORT slot=$REPL_SLOT in_recovery=$IN_RECOVERY"
