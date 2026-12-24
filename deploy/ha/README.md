# 高可用与容量（C-13）

| 能力 | 交付物 | 验证方式 |
| --- | --- | --- |
| 异地备份 | `deploy/baota/backup/backup_offsite.sh`（tar.gz + sha256 + manifest 上传 S3 兼容存储，支持远端保留天数与自动建桶） | vm43 起独立 MinIO 作为异地目标，上传后校验大小/下载校验 sha256 |
| PG 主从与切换 | `deploy/ha/pg/`（准备主库、建备库、提升、自包含演练脚本） | `sudo bash deploy/ha/pg/pg_drill.sh` → ALL PASS |
| ClickHouse 副本 | `deploy/ha/clickhouse/config.d/10_datahub_cluster.xml`、`verify_cluster.sh` + README | 配置模板与迁移步骤；目标环境用 `verify_cluster.sh` 验证副本写入与健康；单机档仍用本地 MergeTree + 备份 |
| MinIO 分布式 | `deploy/ha/minio/docker-compose.distributed.yml`、`verify_distributed.sh` + README | `docker compose ... config` 校验；目标环境用 `verify_distributed.sh` 验证读写探针与 `mc admin info` |
| Docker Compose 生产档 | `deploy/docker/docker-compose.prod.yml` + `.env.prod.2c2g.example` / `.env.prod.4c8g.example` | `docker compose config` 校验通过 |
| 容量压测 | `scripts/bench_capacity.py` + `docs/reports/capacity-2c2g.md` / `capacity-4c8g.md` | vm43（2C2G）实测；4C8G 为外推预估并附复测命令 |
| K8s Helm（可选） | `deploy/helm/datahub`（Chart + values + 全套模板 + README） | `helm lint` 0 failed、`helm template` 渲染 16 个资源通过 |

## 异地备份启用方式

在 `backend/.env` 增加（或通过环境变量覆盖）：

```ini
OFFSITE_ENABLED=true
OFFSITE_S3_ENDPOINT=oss-cn-hangzhou.aliyuncs.com
OFFSITE_S3_ACCESS_KEY=***
OFFSITE_S3_SECRET_KEY=***
OFFSITE_S3_BUCKET=datahub-offsite
OFFSITE_S3_SECURE=true
OFFSITE_S3_PREFIX=backups/
OFFSITE_KEEP_DAYS=14
OFFSITE_INCLUDE_MINIO=false
```

`backup_all.sh` 会在本机 PG/CH/MinIO 备份完成后自动执行 `backup_offsite.sh`；未启用时打印 `skip` 不影响本机备份。

## 容量档位建议

- **2C2G**：仅演示/小数据量；需 4G swap；生产建议关闭非必要扩展、单 API worker、PG `shared_buffers=128MB`、CH 内存上限 384MB。
- **4C8G**：推荐轻量档；API 2 worker、PG `shared_buffers=512MB`、CH 内存上限 1.5GB；日增量 < 5G。
- **8C16G**：多源接入与并发看板场景，可在 prod overlay 基础上按比例调大 `*_CPUS` / `*_MEMORY`。
