#!/usr/bin/env bash
# 异地备份：把本机备份目录打包为 tar.gz（含 sha256 与 manifest），上传到 S3 兼容对象存储（MinIO/OSS/S3）。
# 配置项可写入 backend/.env 或通过环境变量覆盖：
#   OFFSITE_ENABLED=true|false（默认 false，未启用时直接跳过）
#   OFFSITE_S3_ENDPOINT=host:port（不含协议）
#   OFFSITE_S3_ACCESS_KEY / OFFSITE_S3_SECRET_KEY
#   OFFSITE_S3_BUCKET=datahub-offsite（不存在时自动创建）
#   OFFSITE_S3_SECURE=false|true
#   OFFSITE_S3_PREFIX=backups/
#   OFFSITE_KEEP_DAYS=14（远端保留天数，0 表示不清理）
#   OFFSITE_INCLUDE_MINIO=false（是否把 MinIO 镜像目录一并打包上传）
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

OFFSITE_ENABLED="${OFFSITE_ENABLED:-$(env_val OFFSITE_ENABLED false)}"
if [ "$OFFSITE_ENABLED" != "true" ] && [ "$OFFSITE_ENABLED" != "1" ]; then
  echo "[backup_offsite] skip: OFFSITE_ENABLED=$OFFSITE_ENABLED"
  exit 0
fi

OFFSITE_S3_ENDPOINT="${OFFSITE_S3_ENDPOINT:-$(env_val OFFSITE_S3_ENDPOINT '')}"
OFFSITE_S3_ACCESS_KEY="${OFFSITE_S3_ACCESS_KEY:-$(env_val OFFSITE_S3_ACCESS_KEY '')}"
OFFSITE_S3_SECRET_KEY="${OFFSITE_S3_SECRET_KEY:-$(env_val OFFSITE_S3_SECRET_KEY '')}"
OFFSITE_S3_BUCKET="${OFFSITE_S3_BUCKET:-$(env_val OFFSITE_S3_BUCKET datahub-offsite)}"
OFFSITE_S3_SECURE="${OFFSITE_S3_SECURE:-$(env_val OFFSITE_S3_SECURE false)}"
OFFSITE_S3_PREFIX="${OFFSITE_S3_PREFIX:-$(env_val OFFSITE_S3_PREFIX 'backups/')}"
OFFSITE_KEEP_DAYS="${OFFSITE_KEEP_DAYS:-$(env_val OFFSITE_KEEP_DAYS 14)}"
OFFSITE_INCLUDE_MINIO="${OFFSITE_INCLUDE_MINIO:-$(env_val OFFSITE_INCLUDE_MINIO false)}"

if [ -z "$OFFSITE_S3_ENDPOINT" ] || [ -z "$OFFSITE_S3_ACCESS_KEY" ] || [ -z "$OFFSITE_S3_SECRET_KEY" ]; then
  echo "[backup_offsite] FAIL: 缺少 OFFSITE_S3_ENDPOINT / ACCESS_KEY / SECRET_KEY" >&2
  exit 1
fi
if [ ! -x "$PYTHON_BIN" ]; then
  echo "[backup_offsite] FAIL: Python 不可执行：$PYTHON_BIN" >&2
  exit 1
fi

TS="$(date +%Y%m%d_%H%M%S)"
OUT_DIR="$BACKUP_ROOT/offsite"
mkdir -p "$OUT_DIR"
ARCHIVE="$OUT_DIR/datahub_offsite_${TS}.tar.gz"
SHA_FILE="$ARCHIVE.sha256"
MANIFEST="$OUT_DIR/datahub_offsite_${TS}.manifest.json"

ITEMS=()
[ -d "$BACKUP_ROOT/pg" ] && ITEMS+=("pg")
[ -d "$BACKUP_ROOT/clickhouse" ] && ITEMS+=("clickhouse")
if [ "$OFFSITE_INCLUDE_MINIO" = "true" ] || [ "$OFFSITE_INCLUDE_MINIO" = "1" ]; then
  [ -d "$BACKUP_ROOT/minio" ] && ITEMS+=("minio")
fi
if [ "${#ITEMS[@]}" -eq 0 ]; then
  echo "[backup_offsite] FAIL: 备份目录为空：$BACKUP_ROOT" >&2
  exit 1
fi

tar -czf "$ARCHIVE" -C "$BACKUP_ROOT" "${ITEMS[@]}"
SHA="$(sha256sum "$ARCHIVE" | awk '{print $1}')"
printf '%s  %s\n' "$SHA" "$(basename "$ARCHIVE")" > "$SHA_FILE"

"$PYTHON_BIN" - "$ARCHIVE" "$MANIFEST" "$SHA" <<'PY'
import hashlib
import json
import os
import socket
import sys
import tarfile
from datetime import datetime, timezone

archive, manifest, sha = sys.argv[1:4]
with tarfile.open(archive, "r:gz") as tf:
    members = [m.name for m in tf.getmembers() if m.isfile()]
data = {
    "archive": os.path.basename(archive),
    "sha256": sha,
    "size_bytes": os.path.getsize(archive),
    "created_at": datetime.now(timezone.utc).isoformat(),
    "hostname": socket.gethostname(),
    "files": members,
}
with open(manifest, "w", encoding="utf-8") as fh:
    json.dump(data, fh, ensure_ascii=False, indent=2)
PY

export OFFSITE_S3_ENDPOINT OFFSITE_S3_ACCESS_KEY OFFSITE_S3_SECRET_KEY
export OFFSITE_S3_BUCKET OFFSITE_S3_SECURE OFFSITE_S3_PREFIX OFFSITE_KEEP_DAYS
export OFFSITE_ARCHIVE="$ARCHIVE" OFFSITE_SHA_FILE="$SHA_FILE" OFFSITE_MANIFEST="$MANIFEST" OFFSITE_SHA="$SHA"

"$PYTHON_BIN" - <<'PY'
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from minio import Minio

endpoint = os.environ["OFFSITE_S3_ENDPOINT"]
access = os.environ["OFFSITE_S3_ACCESS_KEY"]
secret = os.environ["OFFSITE_S3_SECRET_KEY"]
bucket = os.environ.get("OFFSITE_S3_BUCKET") or "datahub-offsite"
secure = os.environ.get("OFFSITE_S3_SECURE", "false").lower() in ("1", "true", "yes")
prefix = (os.environ.get("OFFSITE_S3_PREFIX") or "").lstrip("/")
if prefix and not prefix.endswith("/"):
    prefix += "/"
keep_days = int(os.environ.get("OFFSITE_KEEP_DAYS") or "0")

client = Minio(endpoint, access_key=access, secret_key=secret, secure=secure)
if not client.bucket_exists(bucket):
    client.make_bucket(bucket)

uploads = [
    Path(os.environ["OFFSITE_ARCHIVE"]),
    Path(os.environ["OFFSITE_SHA_FILE"]),
    Path(os.environ["OFFSITE_MANIFEST"]),
]
for path in uploads:
    key = prefix + path.name
    client.fput_object(bucket, key, str(path))
    stat = client.stat_object(bucket, key)
    if stat.size != path.stat().st_size:
        raise SystemExit(f"[backup_offsite] FAIL: 上传大小不一致 {key} local={path.stat().st_size} remote={stat.size}")
    print(f"[backup_offsite] uploaded {key} size={stat.size}")

pruned = 0
if keep_days > 0:
    cutoff = datetime.now(timezone.utc) - timedelta(days=keep_days)
    for obj in client.list_objects(bucket, prefix=prefix, recursive=True):
        if obj.is_dir or obj.last_modified is None:
            continue
        if obj.last_modified < cutoff:
            client.remove_object(bucket, obj.object_name)
            pruned += 1
print(f"[backup_offsite] OK bucket={bucket} prefix={prefix} archive={Path(os.environ['OFFSITE_ARCHIVE']).name} sha256={os.environ['OFFSITE_SHA']} pruned={pruned}")
PY

SIZE="$(du -h "$ARCHIVE" | cut -f1)"
echo "[backup_offsite] DONE archive=$ARCHIVE size=$SIZE sha256=$SHA bucket=$OFFSITE_S3_BUCKET"
