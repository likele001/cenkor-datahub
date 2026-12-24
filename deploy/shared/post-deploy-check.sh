#!/usr/bin/env bash
# Cenkor DataHub 三形态共用部署自检（16 项，对应 06 篇 /health/deep 与 11 篇第 5 节）。
# 用法：
#   bash deploy/shared/post-deploy-check.sh --form baota [--url http://127.0.0.1:8610]
#   bash deploy/shared/post-deploy-check.sh --form docker --url http://127.0.0.1:8610
#   bash deploy/shared/post-deploy-check.sh --form native --url http://127.0.0.1:8610
# 退出码：0 = 16 项全部 PASS；非 0 = 交付不通过。
set -uo pipefail

FORM="baota"
URL=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --form) FORM="${2:-baota}"; shift 2 ;;
    --url) URL="${2:-}"; shift 2 ;;
    -h|--help)
      echo "用法: $0 [--form baota|docker|native] [--url http://host:port]"
      exit 0
      ;;
    *) echo "未知参数: $1" >&2; exit 2 ;;
  esac
done

case "$FORM" in
  baota|docker|native) ;;
  *) echo "不支持的形态: $FORM（可选 baota|docker|native）" >&2; exit 2 ;;
esac

if [[ -z "$URL" ]]; then
  URL="${PUBLIC_BASE_URL:-http://127.0.0.1:8610}"
fi
URL="${URL%/}"
ENDPOINT="${URL}/api/v1/health/deep"

TMP_BODY="$(mktemp)"
trap 'rm -f "$TMP_BODY"' EXIT

echo "== Cenkor DataHub 部署自检 =="
echo "form=${FORM} endpoint=${ENDPOINT}"

HTTP_CODE="$(curl -sS -m 30 -o "$TMP_BODY" -w '%{http_code}' "$ENDPOINT" 2>/dev/null)"
CURL_RC=$?
if [[ $CURL_RC -ne 0 || -z "$HTTP_CODE" || "$HTTP_CODE" == "000" ]]; then
  echo "FAIL: 无法访问 ${ENDPOINT}（curl exit=${CURL_RC}）"
  echo "  检查 API 是否存活、Nginx 反代 /api/ 是否配置"
  exit 1
fi

PYTHON_BIN="$(command -v python3 || command -v python || true)"
if [[ -z "$PYTHON_BIN" ]]; then
  echo "FAIL: 未找到 python3，无法解析 /health/deep 响应"
  exit 1
fi

"$PYTHON_BIN" - "$TMP_BODY" "$HTTP_CODE" "$FORM" <<'PY'
import json
import sys

body_path, http_code, form = sys.argv[1], sys.argv[2], sys.argv[3]
try:
    with open(body_path, "r", encoding="utf-8") as fh:
        payload = json.load(fh)
except Exception as exc:  # noqa: BLE001
    print(f"FAIL: 响应不是合法 JSON（http={http_code}）：{exc}")
    sys.exit(1)

data = payload.get("data") or {}
checks = data.get("checks") or {}
expected = [f"CHK-{i:02d}" for i in range(1, 17)]
failed = []

print(f"http={http_code} all_ok={data.get('all_ok')} version={data.get('version')}")
for key in expected:
    item = checks.get(key)
    if not isinstance(item, dict):
        print(f"  {key}  MISSING")
        failed.append(key)
        continue
    status = "PASS" if item.get("ok") else "FAIL"
    if not item.get("ok"):
        failed.append(key)
    print(f"  {key}  {status}  {item.get('detail', '')}")

extra = sorted(set(checks) - set(expected))
for key in extra:
    item = checks.get(key) or {}
    status = "PASS" if item.get("ok") else "FAIL"
    print(f"  {key}  {status}  {item.get('detail', '')}")

if len(checks) != 16:
    print(f"FAIL: checks 数量为 {len(checks)}，期望 16")
    failed.append("COUNT")
if not data.get("all_ok"):
    failed.append("all_ok")
if str(http_code) != "200":
    failed.append(f"http={http_code}")

if failed:
    print(f"RESULT: FAIL ({len(failed)} 项未通过: {', '.join(failed)}) form={form}")
    sys.exit(1)
print(f"RESULT: PASS 16/16 form={form}")
sys.exit(0)
PY
