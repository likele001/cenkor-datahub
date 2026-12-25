# 容量压测报告 · 4C8G（外推预估，待 4C8G 实机复测）

> **状态说明**：当前验证机 vm43 为 2C2G，无法提供 4C8G 物理资源，因此本报告为基于 2C2G 实测数据与资源模型的外推预估，
> 并附可直接在 4C8G 目标机执行的复测命令；交付到 4C8G 客户环境后应执行一次复测并以实测结果替换本表。

- 参考实测：`docs/reports/capacity-2c2g.md`（2026-12-24，vm43，2 vCPU / 1962 MiB）
- 中间档实测：`docs/reports/capacity-2c4g.md`（2026-12-25，new2，2 vCPU / 3916 MiB，Docker 形态，7 扩展 + 演示数据）
- 外推依据：API 为 IO + 轻 CPU 型，2C2G 下 CPU 未完全饱和但内存余量仅 440 MiB；4C8G 提供 2× CPU、4× 内存，
  预计吞吐提升 1.6~2.0×、P95 延迟下降 30%~50%，并消除 2C2G 下的内存压力与指标查询长尾。

## 1. 预估接口指标（4C8G / 并发 6 / 每场景 100 请求）

| 场景 | 2C2G 实测吞吐 (req/s) | 4C8G 预估吞吐 (req/s) | 2C2G 实测 P95 (ms) | 4C8G 预估 P95 (ms) | 备注 |
|---|---:|---:|---:|---:|---|
| health | 478.8 | 800~950 | 60.0 | 20~35 | 进程内响应，随 CPU 近线性 |
| sources | 132.3 | 220~260 | 79.0 | 40~60 | PG 连接与查询，内存增大后缓存命中提升 |
| search | 80.6 | 130~160 | 95.1 | 45~70 | 四类检索含扩展服务调用 |
| metrics | 11.3 | 25~40 | 6939.4 | 300~800 | 2C2G 长尾受 CPU/连接争抢影响，4C8G 预计明显缓解，仍建议优化 N+1 查询 |

> 以上为预估区间，不作为验收承诺；以 4C8G 实机复测结果为准。

**2C4G 实测校准（2026-12-25，new2 / Docker / 7 扩展）**：
- `metrics` P95 从 2C2G 的 6939.4ms 降至 331.8ms（长尾消除，已进入 4C8G 预估区间下沿），说明「4G 内存显著缓解指标长尾」的假设成立；
- 内存最低可用 1059 MiB（2C2G 仅 440 MiB），7 扩展 + 演示数据全量运行下仍有 1 GiB 余量；
- `sources`/`search` 吞吐（27.9 / 15.7 req/s）低于 2C2G 原值，原因是该机启用了全部 7 个扩展且为 Docker 形态（2C2G 报告为宝塔形态、扩展更少），并非内存增加导致；4C8G 预估仍以同形态复测为准。

## 2. 资源预算（4C8G 生产档）

| 组件 | CPU 上限 | 内存上限 | 关键参数 |
|---|---:|---:|---|
| PostgreSQL | 1.0 | 1536 MiB | `shared_buffers=512MB`、`effective_cache_size=1536MB`、`max_connections=100` |
| ClickHouse | 1.5 | 2048 MiB | `max_memory_usage≈1.5GB`、`max_threads=4` |
| MinIO | 0.5 | 512 MiB | 单机/分布式客户端 |
| API | 1.0 | 1024 MiB | 2 worker |
| Scheduler | 0.5 | 512 MiB | Dagster |
| Worker | 0.75 | 768 MiB | 同步引擎 |
| Frontend | 0.25 | 128 MiB | Nginx 静态 + 反代 |
| 合计 | ≈4.0 | ≈6.5 GiB（留 1.5 GiB 系统余量） | 见 `deploy/docker/.env.prod.4c8g.example` |

## 3. 复测命令（在 4C8G 目标机执行）

```bash
cd /www/wwwroot/datahub
DATAHUB_ADMIN_PASSWORD='***' python3 scripts/bench_capacity.py \
  --base-url http://127.0.0.1:8610 --username admin --label 4C8G \
  --concurrency 8 --requests 200 --warmup 5 \
  --out docs/reports/capacity-4c8g.md
```

复测时同时记录：`free -m` 峰值、`docker stats`（Compose 形态）或 `ps -eo rss,comm --sort=-rss | head`（宝塔形态）、
ClickHouse `system.query_log` 慢查询，并把本文件状态改为「实测」。
