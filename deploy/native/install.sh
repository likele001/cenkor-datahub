#!/usr/bin/env bash
# Cenkor DataHub 原生 systemd 安装脚本（幂等，可重复执行）。
# 用法：sudo bash deploy/native/install.sh [--data-dir /opt/datahub]
# 依赖：PostgreSQL 16、ClickHouse 24.8、Nginx、MinIO 已按 11 篇 2.1/2.2 就绪。
set -euo pipefail

DATA_DIR="/opt/datahub"
while [[ $# -gt 0 ]]; do
  case "$1" in
    --data-dir) DATA_DIR="${2:?缺少目录参数}"; shift 2 ;;
    -h|--help) echo "用法: $0 [--data-dir /opt/datahub]"; exit 0 ;;
    *) echo "未知参数: $1" >&2; exit 2 ;;
  esac
done
DATA_DIR="${DATA_DIR%/}"

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
APP_DIR="${DATA_DIR}/app"
VENV_DIR="${DATA_DIR}/venv"
RUN_USER="datahub"

if [[ "$(id -u)" -ne 0 ]]; then
  echo "请以 root 运行（sudo）" >&2
  exit 1
fi

if ! id -u "$RUN_USER" >/dev/null 2>&1; then
  useradd -r -m -s /sbin/nologin "$RUN_USER"
fi

mkdir -p "$APP_DIR" "$DATA_DIR/data/dagster" "$DATA_DIR/data/dbt" "$DATA_DIR/data/logs" "$DATA_DIR/data/lake"

if [[ "$REPO_DIR" != "$APP_DIR" ]]; then
  if command -v rsync >/dev/null 2>&1; then
    rsync -a --delete \
      --exclude '.git' --exclude 'node_modules' --exclude 'data' \
      --exclude '__pycache__' --exclude '.venv' \
      "$REPO_DIR/" "$APP_DIR/"
  else
    cp -a "$REPO_DIR/." "$APP_DIR/"
  fi
fi

if [[ ! -f "$APP_DIR/backend/.env" ]]; then
  cp "$APP_DIR/deploy/shared/.env.example" "$APP_DIR/backend/.env"
  echo "[install] 已生成 $APP_DIR/backend/.env，请按 11 篇第 1 节填写后重新执行本脚本"
fi
chmod 600 "$APP_DIR/backend/.env"

# 生产安全（C-03 补充）：首次安装自动生成强随机 APP_SECRET_KEY，
# 避免客户带着 .env.example 的占位值上线（APP_ENV=prod 下弱密钥会被拒绝启动）
if grep -qE '^APP_SECRET_KEY=(|dev_only_change_me|change_me_to_a_random_string_at_least_48_chars)$' "$APP_DIR/backend/.env"; then
  NEW_SECRET="$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')"
  sed -i "s#^APP_SECRET_KEY=.*#APP_SECRET_KEY=${NEW_SECRET}#" "$APP_DIR/backend/.env"
  echo "[install] 已自动生成 APP_SECRET_KEY（48+ 字符随机）"
fi

if [[ ! -x "$VENV_DIR/bin/python3" ]]; then
  if command -v python3.12 >/dev/null 2>&1; then
    python3.12 -m venv "$VENV_DIR"
  else
    python3 -m venv "$VENV_DIR"
  fi
fi
"$VENV_DIR/bin/pip" install -q --upgrade pip
"$VENV_DIR/bin/pip" install -q -r "$APP_DIR/backend/requirements.txt"

chown -R "$RUN_USER:$RUN_USER" "$DATA_DIR"

for unit in datahub-api datahub-scheduler datahub-worker datahub-cdc-listener; do
  sed "s#/opt/datahub#${DATA_DIR}#g" "$APP_DIR/deploy/native/${unit}.service" \
    > "/etc/systemd/system/${unit}.service"
done
systemctl daemon-reload
systemctl enable --now datahub-api datahub-scheduler datahub-worker datahub-cdc-listener

if [[ -d /etc/nginx/conf.d ]]; then
  sed "s#/opt/datahub#${DATA_DIR}#g" "$APP_DIR/deploy/native/nginx.conf" \
    > /etc/nginx/conf.d/datahub.conf
  nginx -t
  systemctl reload nginx 2>/dev/null || nginx -s reload
fi

if (cd "$APP_DIR/backend" && sudo -u "$RUN_USER" "$VENV_DIR/bin/python3" -m alembic upgrade head); then
  echo "[install] 数据库迁移完成"
else
  echo "[install] alembic 升级失败，请检查 backend/.env 后手动执行：cd $APP_DIR/backend && $VENV_DIR/bin/python3 -m alembic upgrade head" >&2
fi

echo "[install] 完成。请构建前端（frontend: npm ci && npm run build && npm run build:plugins），随后执行："
echo "  bash $APP_DIR/deploy/shared/post-deploy-check.sh --form native"
