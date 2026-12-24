#!/usr/bin/env bash
# 主从切换演练（自包含，不影响生产实例）：临时起主库 55432 → pg_basebackup 备库 55433
# → 校验流复制 → 停主库模拟故障 → 提升备库 → 校验可写 → 清理。
# 用法：sudo bash pg_drill.sh
# 环境变量：DRILL_DIR（默认 /tmp/datahub_pg_drill）、PRIMARY_PORT（默认 55432）、REPLICA_PORT（默认 55433）
set -euo pipefail

PG_BIN="${PG_BIN:-$(ls -d /usr/lib/postgresql/*/bin 2>/dev/null | sort -V | tail -1)}"
DRILL_DIR="${DRILL_DIR:-/tmp/datahub_pg_drill}"
PRIMARY_PORT="${PRIMARY_PORT:-55432}"
REPLICA_PORT="${REPLICA_PORT:-55433}"
PG_OS_USER="${PG_OS_USER:-postgres}"
PRIMARY="$DRILL_DIR/primary"
REPLICA="$DRILL_DIR/replica"

if [ "$(id -u)" != "0" ]; then
  echo "[pg_drill] 需要 root 运行（内部 sudo -u $PG_OS_USER）" >&2
  exit 1
fi
if [ -z "$PG_BIN" ] || [ ! -x "$PG_BIN/initdb" ]; then
  echo "[pg_drill] FAIL: 未找到 PostgreSQL 二进制" >&2
  exit 1
fi

cleanup() {
  sudo -u "$PG_OS_USER" "$PG_BIN/pg_ctl" -D "$REPLICA" -m immediate stop >/dev/null 2>&1 || true
  sudo -u "$PG_OS_USER" "$PG_BIN/pg_ctl" -D "$PRIMARY" -m immediate stop >/dev/null 2>&1 || true
}
trap cleanup EXIT

rm -rf "$DRILL_DIR"
mkdir -p "$DRILL_DIR"
chown -R "$PG_OS_USER":"$PG_OS_USER" "$DRILL_DIR"

psql_p() { sudo -u "$PG_OS_USER" "$PG_BIN/psql" -h 127.0.0.1 -p "$1" -U postgres -d postgres -tAc "$2"; }

# 1) 临时主库
sudo -u "$PG_OS_USER" "$PG_BIN/initdb" -D "$PRIMARY" -U postgres --auth=trust --encoding=UTF8 >/dev/null
cat >> "$PRIMARY/postgresql.conf" <<EOF
listen_addresses = '127.0.0.1'
port = $PRIMARY_PORT
unix_socket_directories = '$DRILL_DIR'
wal_level = replica
max_wal_senders = 4
wal_keep_size = '64MB'
hot_standby = on
EOF
echo "host replication all 127.0.0.1/32 trust" >> "$PRIMARY/pg_hba.conf"
sudo -u "$PG_OS_USER" "$PG_BIN/pg_ctl" -D "$PRIMARY" -l "$PRIMARY/primary.log" start >/dev/null
for _ in $(seq 1 30); do
  if "$PG_BIN/pg_isready" -h 127.0.0.1 -p "$PRIMARY_PORT" >/dev/null 2>&1; then break; fi
  sleep 0.5
done
psql_p "$PRIMARY_PORT" "CREATE TABLE drill_orders(id int primary key, note text); INSERT INTO drill_orders VALUES (1,'before-failover');" >/dev/null

# 2) 备库（流复制）
sudo -u "$PG_OS_USER" "$PG_BIN/pg_basebackup" -h 127.0.0.1 -p "$PRIMARY_PORT" -U postgres \
  -D "$REPLICA" -Fp -Xs -R -P >/dev/null
cat >> "$REPLICA/postgresql.auto.conf" <<EOF
port = $REPLICA_PORT
hot_standby = on
listen_addresses = '127.0.0.1'
unix_socket_directories = '$DRILL_DIR'
EOF
sudo -u "$PG_OS_USER" "$PG_BIN/pg_ctl" -D "$REPLICA" -l "$REPLICA/replica.log" start >/dev/null
for _ in $(seq 1 30); do
  if "$PG_BIN/pg_isready" -h 127.0.0.1 -p "$REPLICA_PORT" >/dev/null 2>&1; then break; fi
  sleep 0.5
done
[ "$(psql_p "$REPLICA_PORT" 'SELECT pg_is_in_recovery()')" = "t" ] || { echo "[pg_drill] FAIL: 备库未处于恢复状态" >&2; exit 1; }
[ "$(psql_p "$REPLICA_PORT" 'SELECT note FROM drill_orders WHERE id=1')" = "before-failover" ] || { echo "[pg_drill] FAIL: 初始数据未同步" >&2; exit 1; }

# 3) 校验增量同步
psql_p "$PRIMARY_PORT" "INSERT INTO drill_orders VALUES (2,'streamed');" >/dev/null
for _ in $(seq 1 30); do
  if [ "$(psql_p "$REPLICA_PORT" 'SELECT count(*) FROM drill_orders WHERE id=2')" = "1" ]; then break; fi
  sleep 0.5
done
[ "$(psql_p "$REPLICA_PORT" 'SELECT count(*) FROM drill_orders WHERE id=2')" = "1" ] || { echo "[pg_drill] FAIL: 增量数据未同步到备库" >&2; exit 1; }
echo "[pg_drill] PASS streaming replication (primary:$PRIMARY_PORT -> replica:$REPLICA_PORT)"

# 4) 模拟主库故障并提升备库
sudo -u "$PG_OS_USER" "$PG_BIN/pg_ctl" -D "$PRIMARY" -m fast stop >/dev/null
sudo -u "$PG_OS_USER" "$PG_BIN/pg_ctl" -D "$REPLICA" promote >/dev/null
for _ in $(seq 1 30); do
  if [ "$(psql_p "$REPLICA_PORT" 'SELECT pg_is_in_recovery()')" = "f" ]; then break; fi
  sleep 0.5
done
[ "$(psql_p "$REPLICA_PORT" 'SELECT pg_is_in_recovery()')" = "f" ] || { echo "[pg_drill] FAIL: 备库提升失败" >&2; exit 1; }
psql_p "$REPLICA_PORT" "INSERT INTO drill_orders VALUES (3,'after-promote');" >/dev/null
COUNT="$(psql_p "$REPLICA_PORT" 'SELECT count(*) FROM drill_orders')"
[ "$COUNT" = "3" ] || { echo "[pg_drill] FAIL: 提升后写入校验失败 count=$COUNT" >&2; exit 1; }
echo "[pg_drill] PASS failover promotion, writable rows=$COUNT"
echo "[pg_drill] ALL PASS (drill dir=$DRILL_DIR; cleaned on exit)"
