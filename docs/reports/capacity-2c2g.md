# 容量压测报告 · 2C2G（实测）

- 测试时间：2026-12-24
- 测试环境：vm43（2 vCPU / 1962 MiB 内存 / 48.6 GiB 根分区，已用 55.6%），宝塔形态部署，含 PostgreSQL 18.7、ClickHouse 24.8、MinIO、metric-engine / governance 等扩展
- 压测脚本：`scripts/bench_capacity.py`
- 压测参数：每场景 100 请求、并发 6、预热 3、超时 15s；目标 `http://127.0.0.1:8610`
- 执行命令：

  ```bash
  cd /www/wwwroot/datahub
  DATAHUB_ADMIN_PASSWORD='***' python3 scripts/bench_capacity.py \
    --base-url http://127.0.0.1:8610 --username admin --label 2C2G \
    --concurrency 6 --requests 100 --warmup 3 \
    --out docs/reports/capacity-2c2g.md
  ```

## 1. 接口压测结果

| 场景 | 路径 | 请求数 | 并发 | 成功 | 失败 | 吞吐 (req/s) | 平均 (ms) | P50 (ms) | P95 (ms) | P99 (ms) | 最大 (ms) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| health | `/api/v1/health` | 100 | 6 | 100 | 0 | 478.8 | 12.3 | 8.0 | 60.0 | 62.6 | 64.0 |
| sources | `/api/v1/sources?page=1&page_size=20` | 100 | 6 | 100 | 0 | 132.3 | 44.7 | 37.3 | 79.0 | 276.4 | 277.6 |
| search | `/api/v1/search?q=datahub` | 100 | 6 | 100 | 0 | 80.6 | 73.5 | 72.7 | 95.1 | 113.2 | 119.0 |
| metrics | `/api/v1/metrics?page=1&page_size=20` | 100 | 6 | 100 | 0 | 11.3 | 527.2 | 115.9 | 6939.4 | 6978.5 | 6986.4 |

- 登录接口（含 argon2 校验）单次耗时约 2.5s，属预期（2C 下 argon2id 较慢）；登录有独立限流（30/min）。
- `metrics` 场景出现约 7s 长尾（P95），同期 100% 成功；推测为指标列表扩展查询在 2C 资源下与压测采样争抢 CPU/连接导致，4C8G 档应显著缓解，建议后续对指标列表查询做批量/缓存优化。

## 2. 资源采样

- 内存峰值占用：1522 MiB（最低可用 440 MiB，采样 56 次）
- 根分区最高使用率：55.6%
- 常驻内存 Top 进程：`clickhouse-server` 585 MiB、`dockerd` 169 MiB、`uvicorn` 127 MiB、`minio` 65 MiB、`python`(scheduler/worker) 75 MiB

## 3. 结论

- **2C2G 可运行但余量紧张**：内存最低仅剩 440 MiB，需 4G swap 并限制扩展数量；建议仅用于演示/小数据量。
- 纯 API 轻量接口（health/sources/search）在 2C2G 下可达 80~480 req/s、P95 ≤ 95ms（search），满足小团队日常使用。
- 建议 2C2G 档配置：API 单 worker、PG `shared_buffers=128MB`、CH 内存上限 384MB、MinIO 192MB（见 `deploy/docker/.env.prod.2c2g.example`）。
