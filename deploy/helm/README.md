# Cenkor DataHub Helm Chart（K8s，C-13 可选交付）

```bash
# 1) 构建并推送镜像（后端与前端）
docker build -f deploy/docker/Dockerfile -t <registry>/cenkor-datahub-backend:0.1.0 .
docker build -f deploy/docker/nginx.Dockerfile -t <registry>/cenkor-datahub-frontend:0.1.0 .
# 推送到私有仓库后，安装时用 --set backendImage.repository=... --set frontendImage.repository=...

# 2) 校验与安装
helm lint deploy/helm/datahub
helm template datahub deploy/helm/datahub > /tmp/datahub-rendered.yaml
helm upgrade --install datahub deploy/helm/datahub \
  --namespace datahub --create-namespace \
  --set secrets.appSecretKey='<48+位随机串>' \
  --set secrets.postgresPassword='<强密码>' \
  --set secrets.clickhousePassword='<强密码>' \
  --set secrets.minioSecretKey='<强密码>' \
  --set ingress.enabled=true --set ingress.host=datahub.example.com
```

说明：

- 默认部署单副本 PostgreSQL 16、ClickHouse 24.8、MinIO、API（2 worker）、Scheduler、Worker、Frontend，均带 PVC；
- 外部托管数据库/对象存储时把 `postgres.enabled` / `clickhouse.enabled` / `minio.enabled` 置 `false` 并填写 `external.*`；
- 生产环境请覆盖 `values.yaml` 中的占位 secrets，并按集群 StorageClass 设置 `*.storage.storageClassName`；
- 首次安装后按 `helm get notes datahub` 提示执行迁移与创建管理员。
