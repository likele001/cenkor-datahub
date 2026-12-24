# MinIO 分布式部署（C-13）

- 模板：`docker-compose.distributed.yml`（4 节点 × 1 盘，纠删码 EC:2，允许 1 节点故障）。
- 单机演练：`docker compose -f deploy/ha/minio/docker-compose.distributed.yml config` 校验配置后 `up -d`，API 端口 9041~9044。
- 生产部署：把 4 个 `minioN` 服务分别放到 4 台主机，节点间互通 9000 端口；`MINIO_SERVER_URL` 指向统一入口（Nginx/LB 或 VIP），
  `MINIO_ROOT_USER` / `MINIO_ROOT_PASSWORD` 使用强口令并放入 `.env`。
- 验证：

  ```bash
  mc alias set dh-dist http://127.0.0.1:9041 datahubminio datahubminio_secret
  mc admin info dh-dist
  mc mb dh-dist/datahub-lake && mc mb dh-dist/datahub-backup
  ```

- 应用侧只需把 `MINIO_ENDPOINT` 指向入口地址（或任一存活节点），其余配置不变；备份脚本 `backup_minio.sh` 继续按桶镜像。
