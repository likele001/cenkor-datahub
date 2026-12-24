# ClickHouse 副本配置（C-13）

> 对应设计：[01-架构与部署拓扑.md](../../../datahub-design/01-架构与部署拓扑.md) 第 5 节版本矩阵。
> 单机宝塔/原生/Docker 形态仍使用本地 `MergeTree`，不依赖 Keeper；本目录用于 2 节点高可用部署。

## 1. 拓扑

- 2 个 ClickHouse 节点（`ch-node1` / `ch-node2`），同属分片 `01`，互为副本（`internal_replication=true`）。
- 3 节点 ClickHouse Keeper（`keeper-node1..3`，端口 `9181`），提供副本协调与分布式 DDL。
- 应用连接本机 ClickHouse；故障时由上层（DNS/LVS/业务切换）指向存活节点。

## 2. 部署步骤

1. 在 3 台 Keeper 节点部署 `clickhouse-keeper`，配置 `keeper_server`（`tcp_port 9181`、`server_id`、`raft_configuration` 三节点）。
2. 每个 ClickHouse 节点复制 `config.d/10_datahub_cluster.xml` 到 `/etc/clickhouse-server/config.d/`：
   - 修改 `remote_servers.datahub` 的 host / 密码；
   - 修改 `macros`：两个节点 `shard` 均为 `01`，`replica` 分别为 `node1`、`node2`。
3. 重启并验证集群：

   ```bash
   systemctl restart clickhouse-server
   clickhouse-client --port 9110 -q "SELECT cluster, shard_num, replica_num, host_name FROM system.clusters WHERE cluster='datahub'"
   ```

## 3. 表引擎迁移

现有 `MergeTree` 表需改为 `ReplicatedMergeTree`，统一路径：

```sql
CREATE TABLE datahub_ods.ods_example ON CLUSTER datahub
(
  ...
)
ENGINE = ReplicatedMergeTree('/clickhouse/tables/{shard}/datahub_ods/ods_example', '{replica}')
ORDER BY ...;
```

批量迁移建议：`SHOW CREATE TABLE` 导出 → 替换 `ENGINE = MergeTree` 为
`ENGINE = ReplicatedMergeTree('/clickhouse/tables/{shard}/{database}/{table}', '{replica}')`
→ 新建表 → `INSERT SELECT` 回灌 → 校验行数后 `RENAME`/`EXCHANGE TABLES`。

## 4. 单机形态说明

单机（2C2G / 4C8G 轻量档）不启用本配置，依赖每日 `BACKUP DATABASE ... TO File(zip)` + 异地备份恢复（RPO ≤ 24h）。
需要 RPO≈0 时按上述步骤升级为双节点副本。
