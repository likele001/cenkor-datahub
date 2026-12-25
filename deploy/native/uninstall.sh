#!/usr/bin/env bash
# Cenkor DataHub 原生 systemd 卸载脚本（默认保留数据目录，--purge 才删除）。
# 用法：sudo bash deploy/native/uninstall.sh [--data-dir /opt/datahub] [--purge]
set -uo pipefail

DATA_DIR="/opt/datahub"
PURGE=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --data-dir) DATA_DIR="${2:?缺少目录参数}"; shift 2 ;;
    --purge) PURGE=1; shift ;;
    -h|--help) echo "用法: $0 [--data-dir /opt/datahub] [--purge]"; exit 0 ;;
    *) echo "未知参数: $1" >&2; exit 2 ;;
  esac
done
DATA_DIR="${DATA_DIR%/}"

if [[ "$(id -u)" -ne 0 ]]; then
  echo "请以 root 运行（sudo）" >&2
  exit 1
fi

systemctl disable --now datahub-api datahub-scheduler datahub-worker datahub-cdc-listener 2>/dev/null || true
rm -f /etc/systemd/system/datahub-api.service \
      /etc/systemd/system/datahub-scheduler.service \
      /etc/systemd/system/datahub-worker.service \
      /etc/systemd/system/datahub-cdc-listener.service
systemctl daemon-reload

if [[ -f /etc/nginx/conf.d/datahub.conf ]]; then
  rm -f /etc/nginx/conf.d/datahub.conf
  nginx -t && (systemctl reload nginx 2>/dev/null || nginx -s reload) || true
fi

if [[ "$PURGE" -eq 1 ]]; then
  rm -rf "$DATA_DIR"
  userdel datahub 2>/dev/null || true
  echo "[uninstall] 已卸载服务并删除数据目录 $DATA_DIR"
else
  echo "[uninstall] 已卸载服务，保留数据目录 $DATA_DIR（如需删除请加 --purge）"
fi
