# PostgreSQL 主从与切换演练（C-13）

脚本面向 PostgreSQL 16+（vm43 实测 18.7），默认自动探测 `/usr/lib/postgresql/*/bin`。

| 脚本 | 作用 |
| --- | --- |
| `pg_prepare_primary.sh` | 主库写入 `wal_level=replica`、`max_wal_senders`、`wal_keep_size`、`hot_standby`，创建复制账号并追加 `pg_hba.conf` 复制规则（`wal_level` 变更需重启主库） |
| `pg_setup_replica.sh` | 用 `pg_basebackup -Fp -Xs -R -C -S` 拉取全量并启动流复制备库（只读热备） |
| `pg_promote.sh` | `pg_ctl promote` 提升备库，校验 `pg_is_in_recovery()=f`；`UPDATE_ENV=1` 时备份并更新 `backend/.env` 的 `DB_URL` 端口，可选执行 `RESTART_CMD` |
| `pg_drill.sh` | 自包含演练：临时起主库 55432 → 备库 55433 → 校验流复制/增量同步 → 停主库 → 提升备库 → 写入校验 → 清理（不影响生产实例） |

## 生产主从部署

```bash
# 主库（重启使 wal_level 生效）
sudo -u postgres REPL_PASSWORD='***' bash deploy/ha/pg/pg_prepare_primary.sh
sudo systemctl restart postgresql

# 备库机（数据目录独立磁盘）
sudo REPL_PASSWORD='***' REPLICA_DATA_DIR=/www/datahub-ha/pg-replica \
  PRIMARY_HOST=<主库IP> PRIMARY_PORT=5432 REPLICA_PORT=5433 \
  bash deploy/ha/pg/pg_setup_replica.sh

# 故障切换（在备库机执行）
sudo REPLICA_DATA_DIR=/www/datahub-ha/pg-replica REPLICA_PORT=5433 \
  UPDATE_ENV=1 ENV_FILE=/www/wwwroot/datahub/backend/.env \
  RESTART_CMD='systemctl restart datahub-api datahub-worker datahub-scheduler' \
  bash deploy/ha/pg/pg_promote.sh
```

## 演练（vm43 已执行）

```bash
sudo bash deploy/ha/pg/pg_drill.sh
```

预期输出：`PASS streaming replication`、`PASS failover promotion, writable rows=3`、`ALL PASS`。

> 注意：切换后备库为新主，原主库恢复后需用 `pg_rewind` 重新作为备库接入；应用侧 `DB_URL` 端口/地址需指向新主（`UPDATE_ENV=1` 可自动改端口）。
