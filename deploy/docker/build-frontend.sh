#!/usr/bin/env bash
# Docker 形态前置：在宿主机生成 frontend/dist（API 容器通过 bind mount 读取它做 CHK-11/15）。
# 不要求宿主机安装 Node：直接用 node:22-alpine 容器构建（受限网络可先预拉 node:22-alpine）。
#
# 用法：bash deploy/docker/build-frontend.sh
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
NODE_IMAGE="${NODE_IMAGE:-node:22-alpine}"

cd "$ROOT"
echo "==> 使用 ${NODE_IMAGE} 构建 frontend/dist（repo=${ROOT}）"
docker run --rm \
  --user "$(id -u):$(id -g)" \
  -e HOME=/tmp \
  -e npm_config_cache=/tmp/.npm \
  -v "$ROOT":/src \
  -w /src/frontend \
  "$NODE_IMAGE" \
  sh -c "npm ci --no-audit --no-fund && npm run build && npm run build:plugins"

test -f "$ROOT/frontend/dist/VERSION" || {
  echo "FAIL: 构建完成但缺少 frontend/dist/VERSION" >&2
  exit 1
}
echo "✓ 前端构建完成：dist/VERSION = $(tr -d '\r\n' < "$ROOT/frontend/dist/VERSION")"
echo "  下一步：docker compose -f deploy/docker/docker-compose.yml --env-file deploy/docker/.env.docker up -d --build"
