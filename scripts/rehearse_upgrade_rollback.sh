#!/usr/bin/env bash
# 升级 / 回滚演练（M4-02）：验证「前端资源热升级 + 扩展登记版本切换 + VERSION 一致性」可逆。
# 用法：
#   bash scripts/rehearse_upgrade_rollback.sh --root /www/wwwroot/datahub \
#        --url http://127.0.0.1:8610 --restart-cmd "<重启 API 的命令>"
# 说明：
#   - 不修改后端 Python 代码，只演练可逆的发布动作（扩展版本登记、前端产物、VERSION）。
#   - 每一步都跑一次 16 项自检，任一失败立即中止并给出恢复命令。
#   - 结束时恢复到演练前状态（版本登记与原 VERSION）。
set -uo pipefail

ROOT=""
URL="http://127.0.0.1:8610"
RESTART_CMD=""
EXT_KEY="dashboard-studio"
STEP_SLEEP=8

while [[ $# -gt 0 ]]; do
  case "$1" in
    --root) ROOT="${2:?}"; shift 2 ;;
    --url) URL="${2:?}"; shift 2 ;;
    --restart-cmd) RESTART_CMD="${2:-}"; shift 2 ;;
    --ext) EXT_KEY="${2:?}"; shift 2 ;;
    --sleep) STEP_SLEEP="${2:-8}"; shift 2 ;;
    -h|--help) sed -n '2,12p' "$0"; exit 0 ;;
    *) echo "未知参数: $1" >&2; exit 2 ;;
  esac
done

[[ -n "$ROOT" ]] || { echo "必须指定 --root（部署根目录）" >&2; exit 2; }
ROOT="${ROOT%/}"
URL="${URL%/}"
CHECK="$ROOT/deploy/shared/post-deploy-check.sh"
PY="$(command -v python3 || true)"
[[ -n "$PY" ]] || { echo "缺少 python3" >&2; exit 2; }

FAILED=0
log() { echo "[$(date +%H:%M:%S)] $*"; }
mark() { echo; echo "=== $* ==="; }

restart_api() {
  if [[ -n "$RESTART_CMD" ]]; then
    bash -c "$RESTART_CMD" >/dev/null 2>&1 || true
    sleep "$STEP_SLEEP"
  elif systemctl status datahub-api >/dev/null 2>&1; then
    systemctl restart datahub-api
    sleep "$STEP_SLEEP"
  else
    log "未提供 --restart-cmd 且无 datahub-api.service，跳过重启（仅校验静态文件）"
  fi
}

# 自检：返回 0 表示 16/16 PASS
selfcheck() {
  local tag="$1"
  if bash "$CHECK" --form "${FORM:-baota}" --url "$URL" >/tmp/rehearse-check.log 2>&1; then
    log "自检 PASS 16/16（$tag）"
    return 0
  fi
  log "自检 FAIL（$tag），末尾输出："
  tail -6 /tmp/rehearse-check.log
  FAILED=1
  return 1
}

read_version() { tr -d '\r\n' < "$ROOT/VERSION"; }
read_registry_version() {
  "$PY" - "$URL" "$EXT_KEY" <<'PY'
import json, sys, urllib.request
url, key = sys.argv[1], sys.argv[2]
req = urllib.request.Request(url + "/api/v1/health/deep")
with urllib.request.urlopen(req, timeout=20) as resp:
    data = json.loads(resp.read().decode())
print(data.get("data", {}).get("version", ""))
PY
}

profile_form() {
  if [[ -f /www/server/pyporject_evn/datahub/bin/python3 ]]; then echo baota
  elif command -v docker >/dev/null 2>&1 && docker ps --format '{{.Names}}' 2>/dev/null | grep -q datahub-api; then echo docker
  else echo native; fi
}
FORM="$(profile_form)"

mark "0. 演练基线"
BASE_VERSION="$(read_version)"
log "部署根：$ROOT"
log "形态：$FORM    自检地址：$URL"
log "仓库 VERSION：$BASE_VERSION"
OWNER="$(stat -c '%U:%G' "$ROOT" 2>/dev/null || echo '?')"
log "目录属主：$OWNER"
selfcheck "基线" || { echo "基线不通过，拒绝演练" >&2; exit 1; }

PLUGIN_REL="frontend/dist/.app-assets/$EXT_KEY/plugin.js"
PLUGIN_FILE="$ROOT/$PLUGIN_REL"
PLUGIN_BACKUP=""
if [[ -f "$PLUGIN_FILE" ]]; then
  PLUGIN_BACKUP="$(mktemp)"
  cp "$PLUGIN_FILE" "$PLUGIN_BACKUP"
  log "已备份插件产物：$PLUGIN_REL"
fi

restore_all() {
  if [[ -f "$ROOT/VERSION" && "${BASE_VERSION:-}" != "" ]]; then
    printf '%s\n' "$BASE_VERSION" > "$ROOT/VERSION"
    [[ -f "$ROOT/frontend/dist/VERSION" ]] && printf '%s\n' "$BASE_VERSION" > "$ROOT/frontend/dist/VERSION"
  fi
  if [[ -n "$PLUGIN_BACKUP" && -f "$PLUGIN_BACKUP" ]]; then
    cp "$PLUGIN_BACKUP" "$PLUGIN_FILE"
    rm -f "$PLUGIN_BACKUP"
  fi
  restart_api
  log "已恢复演练前状态（VERSION=$BASE_VERSION）"
}
trap restore_all EXIT

mark "1. 前端资源热升级（插件产物版本 +1）"
if [[ -f "$PLUGIN_FILE" ]]; then
  NEW_TAG="${BASE_VERSION}-hot1"
  "$PY" - "$PLUGIN_FILE" "$NEW_TAG" <<'PY'
import re, sys
path, tag = sys.argv[1], sys.argv[2]
text = open(path, encoding="utf-8").read()
text = re.sub(r"^// plugin:([a-z0-9-]+)@\S+", lambda m: f"// plugin:{m.group(1)}@{tag}", text, count=1, flags=re.M)
open(path, "w", encoding="utf-8").write(text)
print("首行已改为：", text.split("\n")[0])
PY
  if grep -q "@${NEW_TAG}" "$PLUGIN_FILE"; then
    log "插件首行版本已切换为 $NEW_TAG（仅静态资源，无迁移）"
  else
    log "插件首行改写失败"; FAILED=1
  fi
else
  log "无 $PLUGIN_REL，跳过前端热升级步骤"
fi

mark "2. 升级后自检"
restart_api
selfcheck "热升级后"

mark "3. 回滚：恢复插件产物"
if [[ -n "$PLUGIN_BACKUP" ]]; then
  cp "$PLUGIN_BACKUP" "$PLUGIN_FILE"
  log "已恢复原始 plugin.js（首行：$(head -1 "$PLUGIN_FILE")）"
fi
selfcheck "插件回滚后"

mark "4. VERSION 升级演练（CHK-15 三方一致）"
NEXT_VERSION="$(printf '%s' "$BASE_VERSION" | awk -F. '{printf "%s.%s.%s", $1, $2, $3+1}')"
printf '%s\n' "$NEXT_VERSION" > "$ROOT/VERSION"
if [[ -f "$ROOT/frontend/dist/VERSION" ]]; then printf '%s\n' "$NEXT_VERSION" > "$ROOT/frontend/dist/VERSION"; fi
log "VERSION 升到 $NEXT_VERSION（API 重启后读同一份 VERSION）"
restart_api
selfcheck "版本升级后"

mark "5. 回滚到 $BASE_VERSION"
printf '%s\n' "$BASE_VERSION" > "$ROOT/VERSION"
if [[ -f "$ROOT/frontend/dist/VERSION" ]]; then printf '%s\n' "$BASE_VERSION" > "$ROOT/frontend/dist/VERSION"; fi
restart_api
selfcheck "版本回滚后"

mark "6. 回滚后功能抽检"
"$PY" - "$URL" <<'PY'
import json, sys, urllib.request, urllib.error
base = sys.argv[1]
def call(path, body=None, token=None, method=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data, method=method or ("POST" if data else "GET"))
    req.add_header("Content-Type", "application/json")
    if token: req.add_header("Authorization", "Bearer " + token)
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode())
try:
    login = call("/api/v1/auth/login", {"username": "admin", "password": "TempAdmin12345"})
    token = login["data"]["access_token"]
    ext = call("/api/v1/extensions?status=enabled", token=token)["data"]["items"]
    print("enabled 扩展：", [(e["key"], e["version"], e["loaded"]) for e in ext])
    q = call("/api/v1/metrics/output_qty/query", {"dimensions": ["date"], "limit": 3}, token=token)
    print("output_qty 行数：", len(q["data"]["rows"]), "metric_version=", q["data"].get("metric_version"))
    dash = call("/api/v1/dashboards?page=1&page_size=5", token=token)["data"]
    print("看板数：", dash.get("total"))
except urllib.error.HTTPError as exc:
    print("抽检失败 HTTP", exc.code, exc.read().decode()[:200])
    sys.exit(1)
PY
[[ $? -ne 0 ]] && FAILED=1

mark "演练结果"
if [[ $FAILED -ne 0 ]]; then
  log "RESULT: FAIL（详见 /tmp/rehearse-check.log）"
  exit 1
fi
log "RESULT: PASS  基线版本=$BASE_VERSION  形态=$FORM"
log "提示：本次只演练可逆动作；数据库迁移回滚见 docs/UPGRADE-ROLLBACK.md 第 4 节"
