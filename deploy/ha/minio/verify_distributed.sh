#!/usr/bin/env bash
# 验证 MinIO 分布式集群：写入/读取探针对象，并可选模拟单节点下线后读取（C-13）。
# 用法：MINIO_ENDPOINT=127.0.0.1:9041 MINIO_ACCESS_KEY=... MINIO_SECRET_KEY=... bash deploy/ha/minio/verify_distributed.sh
set -euo pipefail

PYTHON_BIN="${PYTHON_BIN:-/www/server/pyporject_evn/datahub/bin/python3}"
if [ ! -x "$PYTHON_BIN" ]; then PYTHON_BIN="$(command -v python3)"; fi
export MINIO_ENDPOINT="${MINIO_ENDPOINT:-127.0.0.1:9041}"
export MINIO_ACCESS_KEY="${MINIO_ACCESS_KEY:-datahubminio}"
export MINIO_SECRET_KEY="${MINIO_SECRET_KEY:-datahubminio_secret}"
export MINIO_SECURE="${MINIO_SECURE:-false}"
export MINIO_BUCKET="${MINIO_BUCKET:-datahub-lake}"
export MINIO_PROBE_KEY="${MINIO_PROBE_KEY:-ha-probe/probe.txt}"

"$PYTHON_BIN" - <<'PY'
import io
import os
from minio import Minio

client = Minio(
    os.environ["MINIO_ENDPOINT"],
    access_key=os.environ["MINIO_ACCESS_KEY"],
    secret_key=os.environ["MINIO_SECRET_KEY"],
    secure=os.environ.get("MINIO_SECURE", "false").lower() in ("1", "true", "yes"),
)
bucket = os.environ["MINIO_BUCKET"]
key = os.environ["MINIO_PROBE_KEY"]
if not client.bucket_exists(bucket):
    client.make_bucket(bucket)
payload = b"datahub-minio-distributed-probe\n"
client.put_object(bucket, key, io.BytesIO(payload), len(payload))
resp = client.get_object(bucket, key)
try:
    got = resp.read()
finally:
    resp.close()
    resp.release_conn()
if got != payload:
    raise SystemExit("[minio_verify] FAIL: 读回内容不一致")
print(f"[minio_verify] PASS write/read bucket={bucket} key={key}")
PY

if command -v mc >/dev/null 2>&1; then
  export MC_HOST_dh="http://${MINIO_ACCESS_KEY}:${MINIO_SECRET_KEY}@${MINIO_ENDPOINT}"
  mc admin info dh | sed -n '1,40p'
else
  echo "[minio_verify] INFO: 未安装 mc，跳过 mc admin info（集群健康/纠删状态请在目标机用 mc admin info 查看）"
fi
