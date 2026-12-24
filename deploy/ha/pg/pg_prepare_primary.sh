#!/usr/bin/env bash
# 在主库上准备流复制：wal_level=replica、复制账号、pg_hba 放行（本机/复制网段）。
# 用法：sudo -u postgres bash pg_prepare_primary.sh
# 环境变量：PGDATA（默认 /var/lib/postgresql/<ver>/main）、PG_PORT（默认 5432）、
#           REPL_USER（默认 replicator）、REPL_PASSWORD（必填）、REPL_CIDR（默认 127.0.0.1/32）
set -euo pipefail

PG_BIN="${PG_BIN:-$(ls -d /usr/lib/postgresql/*/bin 2>/dev/null | sort -V | tail -1)}"
PGDATA="${PGDATA:-$(sudo -u postgres psql -p "${PG_PORT:-5432}" -tAc 'SHOW data_directory' 2>/dev/null || true)}"
PG_PORT="${PG_PORT:-5432}"
REPL_USER="${REPL_USER:-replicator}"
REPL_PASSWORD="${REPL_PASSWORD:?请设置 REPL_PASSWORD}"
REPL_CIDR="${REPL_CIDR:-127.0.0.1/32}"

if [ -z "$PG_BIN" ] || [ ! -x "$PG_BIN/psql" ]; then
  echo "[pg_prepare_primary] FAIL: 未找到 PostgreSQL 二进制" >&2
  exit 1
fi

PSQL=("$PG_BIN/psql" -p "$PG_PORT" -v ON_ERROR_STOP=1)
"${PSQL[@]}" -c "ALTER SYSTEM SET wal_level = 'replica';"
"${PSQL[@]}" -c "ALTER SYSTEM SET max_wal_senders = 10;"
"${PSQL[@]}" -c "ALTER SYSTEM SET wal_keep_size = '256MB';"
"${PSQL[@]}" -c "ALTER SYSTEM SET hot_standby = 'on';"
"${PSQL[@]}" -c "DO \$\$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '$REPL_USER') THEN CREATE ROLE $REPL_USER WITH REPLICATION LOGIN PASSWORD '$REPL_PASSWORD'; ELSE ALTER ROLE $REPL_USER WITH REPLICATION LOGIN PASSWORD '$REPL_PASSWORD'; END IF; END \$\$;"

HBA_LINE="host    replication    $REPL_USER    $REPL_CIDR    scram-sha-256"
if [ -n "$PGDATA" ] && [ -f "$PGDATA/pg_hba.conf" ]; then
  if ! grep -qF "$HBA_LINE" "$PGDATA/pg_hba.conf"; then
    printf '\n# Cenkor DataHub streaming replication\n%s\n' "$HBA_LINE" >> "$PGDATA/pg_hba.conf"
  fi
  "${PSQL[@]}" -c "SELECT pg_reload_conf();"
else
  echo "[pg_prepare_primary] WARN: 未定位 PGDATA，请手动把以下行加入 pg_hba.conf：$HBA_LINE" >&2
fi

echo "[pg_prepare_primary] 已写入 wal_level/max_wal_senders/复制账号；wal_level 变更需要重启 PostgreSQL 后生效"
"${PSQL[@]}" -tAc "SHOW wal_level;"
