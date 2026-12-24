#!/usr/bin/env bash
# MinIO 桶镜像备份：优先 mc mirror；未安装 mc 时用 venv 的 minio SDK 做等价镜像（增量按对象大小跳过）。
set -euo pipefail

BACKUP_ROOT="${BACKUP_ROOT:-/www/wwwroot/datahub/data/backups}"
ENV_FILE="${ENV_FILE:-/www/wwwroot/datahub/backend/.env}"
PYTHON_BIN="${PYTHON_BIN:-/www/server/pyporject_evn/datahub/bin/python3}"

# .env 含未加引号的空格值（如 APP_NAME=Cenkor DataHub），不能直接 source，逐行解析 KEY=VALUE
env_val() {
  local key="$1" default="${2:-}" value=""
  if [ -f "$ENV_FILE" ]; then
    value="$(grep -E "^${key}=" "$ENV_FILE" | tail -n1 | cut -d= -f2-)"
  fi
  if [ -z "$value" ]; then value="$default"; fi
  printf '%s' "$value"
}

MINIO_ENDPOINT="${MINIO_ENDPOINT:-$(env_val MINIO_ENDPOINT 127.0.0.1:9020)}"
MINIO_ACCESS_KEY="${MINIO_ACCESS_KEY:-$(env_val MINIO_ACCESS_KEY '')}"
MINIO_SECRET_KEY="${MINIO_SECRET_KEY:-$(env_val MINIO_SECRET_KEY '')}"
MINIO_SECURE="${MINIO_SECURE:-$(env_val MINIO_SECURE false)}"
BUCKETS="${MINIO_BACKUP_BUCKETS:-$(env_val MINIO_BUCKET_LAKE datahub-lake) $(env_val MINIO_BUCKET_BACKUP datahub-backup)}"
OUT_DIR="$BACKUP_ROOT/minio"
mkdir -p "$OUT_DIR"

export BACKUP_ROOT MINIO_ENDPOINT MINIO_ACCESS_KEY MINIO_SECRET_KEY MINIO_SECURE MINIO_BUCKETS="$BUCKETS"

if command -v mc >/dev/null 2>&1; then
  SCHEME="http"
  if [ "$MINIO_SECURE" = "true" ] || [ "$MINIO_SECURE" = "1" ]; then SCHEME="https"; fi
  export "MC_HOST_datahub=${SCHEME}://${MINIO_ACCESS_KEY}:${MINIO_SECRET_KEY}@${MINIO_ENDPOINT}"
  for bucket in $BUCKETS; do
    if mc stat "datahub/$bucket" >/dev/null 2>&1; then
      mc mirror --overwrite "datahub/$bucket" "$OUT_DIR/$bucket" >/dev/null
      echo "[backup_minio] OK (mc mirror) $bucket -> $OUT_DIR/$bucket"
    else
      echo "[backup_minio] skip missing bucket $bucket"
    fi
  done
  exit 0
fi

if [ ! -x "$PYTHON_BIN" ]; then
  echo "[backup_minio] FAIL: 未找到 mc，且 Python 不可执行：$PYTHON_BIN" >&2
  exit 1
fi

"$PYTHON_BIN" - <<'PY'
import os
import sys
from pathlib import Path

from minio import Minio

endpoint = os.environ.get("MINIO_ENDPOINT", "127.0.0.1:9020")
access = os.environ.get("MINIO_ACCESS_KEY", "")
secret = os.environ.get("MINIO_SECRET_KEY", "")
secure = os.environ.get("MINIO_SECURE", "false").lower() in ("1", "true", "yes")
buckets = [b for b in os.environ.get("MINIO_BUCKETS", "").split() if b]
root = Path(os.environ.get("BACKUP_ROOT", "/www/wwwroot/datahub/data/backups")) / "minio"

client = Minio(endpoint, access_key=access, secret_key=secret, secure=secure)
total = 0
copied = 0
for bucket in buckets:
    if not client.bucket_exists(bucket):
        print(f"[backup_minio] skip missing bucket {bucket}")
        continue
    for obj in client.list_objects(bucket, recursive=True):
        if obj.is_dir:
            continue
        dest = root / bucket / obj.object_name
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists() and dest.stat().st_size == obj.size:
            os.utime(dest, None)
            total += 1
            continue
        resp = client.get_object(bucket, obj.object_name)
        try:
            with open(dest, "wb") as fh:
                for chunk in resp.stream(1024 * 1024):
                    fh.write(chunk)
        finally:
            resp.close()
            resp.release_conn()
        copied += 1
        total += 1
print(f"[backup_minio] OK (python sdk mirror) buckets={len(buckets)} objects={total} copied={copied} -> {root}")
PY
