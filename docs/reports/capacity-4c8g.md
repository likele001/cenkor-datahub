# 容量压测报告 · 4C8G（实测）

- 生成时间：2026-12-25 20:58:52
- 目标 API：`http://127.0.0.1:28610`
- 压测参数：每个场景 200 请求、并发 8、超时 15.0s、预热 5 次
- 主机：`LAPTOP-5KVSH5CN`（笔记本 WSL2 / Ubuntu）· 5 vCPU · 内存 5928 MiB（WSL2 动态内存，观测上限约 7764 MiB）· 根分区 1006.9 GiB（已用 1.4%）
- 系统：Linux 6.18.58.1-microsoft-standard-WSL2 · Python 3.14.4
- 登录接口耗时：143.1 ms
- 部署形态：Docker Compose（独立 bench 项目，干净 main `bfc771b` / VERSION 0.3.0），已启用全部 7 个扩展（metric-engine / governance / manufacturing-metrics / dashboard-studio / ai-query / data-service / enterprise），含演示数据（dbt 11 模型）

> **环境说明**：本次在笔记本 WSL2 上按 4C8G 档压测，但未对 WSL2 做硬性 4C8G 限制，实际可用 5 vCPU、动态内存（报告生成时 5928 MiB，压测期间峰值占用 3765 MiB）；WSL 宿主另有一个预置 `mariadbd` 进程（约 146 MiB）。本报告替换原先基于 2C2G 外推的预估表，作为 4C8G 档实测参考；交付 4C8G 实体机后可按第 5 节命令复测对照。

## 1. 接口压测结果

| 场景 | 路径 | 请求数 | 并发 | 成功 | 失败 | 吞吐 (req/s) | 平均 (ms) | P50 (ms) | P95 (ms) | P99 (ms) | 最大 (ms) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| health | `/api/v1/health` | 200 | 8 | 200 | 0 | 211.3 | 37.3 | 34.1 | 57.2 | 63.3 | 66.5 |
| sources | `/api/v1/sources?page=1&page_size=20` | 200 | 8 | 200 | 0 | 39.1 | 202.4 | 189.8 | 311.1 | 444.2 | 480.4 |
| search | `/api/v1/search?q=datahub` | 200 | 8 | 200 | 0 | 24.1 | 327.7 | 309.0 | 447.7 | 491.8 | 517.1 |
| metrics | `/api/v1/metrics?page=1&page_size=20` | 200 | 8 | 200 | 0 | 18.4 | 433.4 | 414.1 | 563.7 | 646.1 | 747.6 |

全部 800 个请求均返回 HTTP 200，失败 0。

## 2. 资源采样

- 内存峰值占用：3765 MiB（最低可用 2163 MiB，采样 126 次）
- 根分区最高使用率：1.4%

压测期间 WSL 宿主机 RSS Top（含宿主进程，非容器内分解）：

| 进程 | 常驻内存 (MiB) |
|---|---:|
| `clickhouse-serv` | 707.7 |
| `clickhouse-serv` | 546.2 |
| `uvicorn` | 178.1 |
| `python3.12` | 155.0 |
| `python3.12` | 154.8 |
| `mariadbd`（WSL 宿主预置进程） | 146.4 |
| `python3.12` | 143.9 |
| `python3.12` | 143.6 |

压测结束后 `docker stats --no-stream`（空闲态）：

| 容器 | 内存 |
|---|---:|
| clickhouse | 576.6 MiB |
| scheduler | 520.7 MiB |
| api | 145.1 MiB |
| minio | 127.9 MiB |
| worker | 101.9 MiB |
| postgres | 91.6 MiB |
| frontend | 9.3 MiB |

## 3. 对比与结论

**与 2C4G 实测对照**（`docs/reports/capacity-2c4g.md`：new2 / 2 vCPU / 3916 MiB / Docker / 7 扩展，并发 6、每场景 100 请求）：

| 场景 | 2C4G 吞吐 (req/s) | 4C8G(WSL) 吞吐 (req/s) | 2C4G P95 (ms) | 4C8G(WSL) P95 (ms) |
|---|---:|---:|---:|---:|
| health | 134.2 | 211.3 | 70.7 | 57.2 |
| sources | 27.9 | 39.1 | 338.1 | 311.1 |
| search | 15.7 | 24.1 | 540.6 | 447.7 |
| metrics | 33.4 | 18.4 | 331.8 | 563.7 |

- 4C8G 档下 health / sources / search 吞吐较 2C4G 提升约 40%~54%，P95 下降约 8%~17%，且全部请求成功，无超时与错误。
- 资源余量充足：7 扩展 + 演示数据全量运行时内存峰值 3765 MiB、最低可用 2163 MiB，根分区占用极低，无 OOM 或降级。
- `metrics` 在 WSL 上吞吐反而低于 2C4G（18.4 vs 33.4 req/s，P95 563.7 vs 331.8ms）：本次并发更高（8 vs 6）且指标列表存在逐条汇总查询（N+1），在 WSL2 虚拟化与单 worker 下被放大；建议 4C8G 生产档按 `deploy/docker/.env.prod.4c8g.example` 启用 `API_WORKERS=2` 与资源上限，并对指标列表查询做批量/缓存优化后再复测。
- 本次未硬性限制到 4C8G，结果为 WSL2 环境实测；4C8G 实体机交付后请按第 5 节复测并以实测值更新本表。

## 4. 资源预算（4C8G 生产档）

| 组件 | CPU 上限 | 内存上限 | 关键参数 |
|---|---:|---:|---|
| PostgreSQL | 1.0 | 1536 MiB | `shared_buffers=512MB`、`effective_cache_size=1536MB`、`max_connections=100` |
| ClickHouse | 1.5 | 2048 MiB | `max_memory_usage≈1.5GB`、`max_threads=4` |
| MinIO | 0.5 | 512 MiB | 单机/分布式客户端 |
| API | 1.0 | 1024 MiB | `API_WORKERS=2` |
| Scheduler | 0.5 | 512 MiB | Dagster |
| Worker | 0.75 | 768 MiB | 同步引擎 |
| Frontend | 0.25 | 128 MiB | Nginx 静态 + 反代 |
| 合计 | ≈4.0 | ≈6.5 GiB（留 1.5 GiB 系统余量） | 见 `deploy/docker/.env.prod.4c8g.example` |

## 5. 复测命令（在 4C8G 目标机执行）

```bash
cd /www/wwwroot/datahub
DATAHUB_ADMIN_PASSWORD='***' python3 scripts/bench_capacity.py \
  --base-url http://127.0.0.1:8610 --username admin --label 4C8G \
  --concurrency 8 --requests 200 --warmup 5 \
  --out docs/reports/capacity-4c8g.md
```

复测时同时记录：`free -m` 峰值、`docker stats`（Compose 形态）或 `ps -eo rss,comm --sort=-rss | head`（宝塔形态）、
ClickHouse `system.query_log` 慢查询，并把本文件状态改为「实测」。
