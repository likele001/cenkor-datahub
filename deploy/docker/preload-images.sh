#!/usr/bin/env bash
# 受限网络下预拉基础镜像（DNS 污染 / registry 不可达 / 镜像站限速时使用）
#
# 原理：经镜像站拉取后打回官方标签，`docker compose up --build` 直接命中本地镜像，
#       不再访问 registry-1.docker.io。
#
# 用法：
#   MIRROR=https://docker.m.daocloud.io bash deploy/docker/preload-images.sh
#   MINIO_SRC=pgsty/minio:latest bash deploy/docker/preload-images.sh
#
# 说明：
#   - docker.io 的 minio/minio 已全线下架（latest 与 RELEASE 标签均不存在），
#     默认改拉社区同源重建镜像 pgsty/minio（命令/端口与 minio 一致）。
#   - 镜像站对大镜像（ClickHouse ~1GB）可能限速到 0 字节/秒，表现为 `Pull complete` 后长时间无进展；
#     此时换 MIRROR，或在有网机器上 `docker save` 后离线 `docker load`。
set -euo pipefail

MIRROR="${MIRROR:-https://docker.m.daocloud.io}"
MIRROR_HOST="${MIRROR#https://}"
MIRROR_HOST="${MIRROR_HOST%/}"
MINIO_SRC="${MINIO_SRC:-pgsty/minio:latest}"
MINIO_TARGET="${MINIO_TARGET:-minio/minio:latest}"

IMAGES=(
  "postgres:16"
  "clickhouse/clickhouse-server:24.8"
  "python:3.12-slim"
  "node:22-alpine"
  "nginx:1.27-alpine"
)

pull_and_tag() {
  src="$1"
  target="$2"
  echo "==> ${src}"
  if ! docker pull "${src}"; then
    echo "    !! 拉取失败：${src}（换 MIRROR 或改用离线 docker load）" >&2
    return 1
  fi
  if [ "${src}" != "${target}" ]; then
    docker tag "${src}" "${target}"
    echo "    已标记为 ${target}"
  fi
}

for img in "${IMAGES[@]}"; do
  case "$img" in
    postgres:* | python:* | node:* | nginx:* | redis:* | mysql:*)
      pull_and_tag "${MIRROR_HOST}/library/${img}" "${img}"
      ;;
    *)
      pull_and_tag "${MIRROR_HOST}/${img}" "${img}"
      ;;
  esac
done

pull_and_tag "${MIRROR_HOST}/${MINIO_SRC}" "${MINIO_TARGET}"

echo "==> 本地基础镜像"
docker images --format '{{.Repository}}:{{.Tag}} {{.Size}}' |
  grep -E '^(postgres|clickhouse|minio|python|node|nginx):' || true

echo "==> 离线机器：docker save -o datahub-images.tar postgres:16 clickhouse/clickhouse-server:24.8 \\"
echo "            minio/minio:latest python:3.12-slim node:22-alpine nginx:1.27-alpine"
echo "==> 下一步：docker compose -f deploy/docker/docker-compose.yml --env-file deploy/docker/.env.docker up -d --build"
