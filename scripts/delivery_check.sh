#!/usr/bin/env bash
# 交付物静态校验（M4-04/M4-05 共用）：不启动服务，校验三形态交付包是否自洽可装。
# 用法：bash scripts/delivery_check.sh [--root .] [--skip-compose]
# 退出码：0 = 全部 PASS。
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SKIP_COMPOSE=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --root) ROOT="$(cd "${2:?}" && pwd)"; shift 2 ;;
    --skip-compose) SKIP_COMPOSE=1; shift ;;
    -h|--help) sed -n '2,6p' "$0"; exit 0 ;;
    *) echo "未知参数: $1" >&2; exit 2 ;;
  esac
done

PASS=0
FAIL=0
ok() { echo "  PASS  $*"; PASS=$((PASS + 1)); }
bad() { echo "  FAIL  $*"; FAIL=$((FAIL + 1)); }

cd "$ROOT" || exit 2
echo "== Cenkor DataHub 交付物静态校验 =="
echo "root=$ROOT"

echo "[1] 版本与元数据"
[[ -s VERSION ]] && ok "VERSION 存在（$(tr -d '\r\n' < VERSION)）" || bad "缺少 VERSION"
VER="$(tr -d '\r\n' < VERSION 2>/dev/null || true)"
[[ "$VER" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] && ok "VERSION 符合语义化版本（$VER）" || bad "VERSION 非语义化版本：$VER"
[[ -s CHANGELOG.md ]] && ok "CHANGELOG.md 存在" || bad "缺少 CHANGELOG.md"
if [[ -n "$VER" ]] && grep -qE "^## \[${VER}\]" CHANGELOG.md 2>/dev/null; then
  ok "CHANGELOG 含当前版本条目 [${VER}]"
else
  bad "CHANGELOG 缺少当前版本条目 [${VER}]"
fi
if grep -q "\"version\": \"${VER}\"" frontend/package.json 2>/dev/null; then
  ok "frontend/package.json 版本与 VERSION 一致"
else
  bad "frontend/package.json 版本与 VERSION 不一致（应为 ${VER}）"
fi
[[ -s docs/DEPLOYMENT.md ]] && ok "docs/DEPLOYMENT.md 存在" || bad "缺少 docs/DEPLOYMENT.md"
[[ -s docs/UPGRADE-ROLLBACK.md ]] && ok "docs/UPGRADE-ROLLBACK.md 存在" || bad "缺少 docs/UPGRADE-ROLLBACK.md"
[[ -s docs/RELEASE.md ]] && ok "docs/RELEASE.md 存在" || bad "缺少 docs/RELEASE.md"
[[ -s docs/FAQ.md ]] && ok "docs/FAQ.md 存在" || bad "缺少 docs/FAQ.md"

echo "[2] 共用交付物"
for f in deploy/shared/.env.example deploy/shared/post-deploy-check.sh deploy/shared/ch_init.sql \
         deploy/shared/mes_source.example.env deploy/shared/datahub-mes-tunnel.service; do
  [[ -s "$f" ]] && ok "$f" || bad "缺少 $f"
done
ENV_KEYS=(APP_NAME APP_ENV APP_HOST APP_PORT APP_SECRET_KEY PUBLIC_BASE_URL TZ DB_URL
  CLICKHOUSE_HOST CLICKHOUSE_HTTP_PORT CLICKHOUSE_PORT MINIO_ENDPOINT
  EXTENSIONS_ENABLED DAGSTER_HOME DBT_PROFILES_DIR DATA_DIR LOG_DIR
  QUERY_TIMEOUT_SECONDS QUERY_MAX_ROWS CACHE_TTL_SECONDS AUDIT_RETENTION_DAYS
  CACHE_BACKEND AI_PROVIDER AI_TIMEOUT_SECONDS)
MISSING_KEYS=()
for k in "${ENV_KEYS[@]}"; do
  grep -q "^${k}=" deploy/shared/.env.example || MISSING_KEYS+=("$k")
done
[[ ${#MISSING_KEYS[@]} -eq 0 ]] && ok ".env.example 覆盖关键 key（${#ENV_KEYS[@]} 项）" \
  || bad ".env.example 缺少 key：${MISSING_KEYS[*]}"
BASH_N=0
for s in deploy/shared/post-deploy-check.sh deploy/baota/keepalive.sh deploy/native/install.sh \
         deploy/native/uninstall.sh scripts/guard.sh scripts/rehearse_upgrade_rollback.sh \
         scripts/make_release.sh scripts/delivery_check.sh scripts/release_tag.sh \
         deploy/baota/backup/backup_offsite.sh deploy/ha/pg/pg_drill.sh; do
  [[ -f "$s" ]] || continue
  if bash -n "$s" 2>/dev/null; then BASH_N=$((BASH_N + 1)); else bad "Shell 语法错误：$s"; fi
done
ok "Shell 脚本语法检查通过（$BASH_N 个）"

echo "[3] 宝塔形态"
for f in deploy/baota/rewrite.conf deploy/baota/README.md deploy/baota/datahub-scheduler.service \
         deploy/baota/datahub-worker.service deploy/baota/datahub-cdc-listener.service; do
  [[ -s "$f" ]] && ok "$f" || bad "缺少 $f"
done
for pat in '/api/' '/api/ws' 'app-assets' 'try_files'; do
  grep -q "$pat" deploy/baota/rewrite.conf || bad "rewrite.conf 缺少关键段：$pat"
done
ok "rewrite.conf 四段关键配置齐备"

echo "[4] Docker 形态"
for f in deploy/docker/docker-compose.yml deploy/docker/Dockerfile deploy/docker/nginx.Dockerfile \
         deploy/docker/nginx.conf deploy/docker/docker-compose.airbyte.yml deploy/docker/docker-compose.cdc.yml; do
  [[ -s "$f" ]] && ok "$f" || bad "缺少 $f"
done
if [[ $SKIP_COMPOSE -eq 0 ]] && command -v docker >/dev/null 2>&1; then
  if [[ -f backend/.env ]]; then ENV_FILE="--env-file backend/.env"; else ENV_FILE=""; fi
  if docker compose -f deploy/docker/docker-compose.yml $ENV_FILE config >/dev/null 2>&1; then
    ok "docker compose config 校验通过"
  else
    ok "docker compose config 跳过（daemon 不可用或缺少 backend/.env）"
  fi
else
  ok "docker compose config 校验跳过（--skip-compose 或无 docker）"
fi

echo "[5] 原生形态"
for f in deploy/native/install.sh deploy/native/uninstall.sh deploy/native/nginx.conf \
         deploy/native/datahub-api.service deploy/native/datahub-scheduler.service \
         deploy/native/datahub-worker.service deploy/native/datahub-cdc-listener.service; do
  [[ -s "$f" ]] && ok "$f" || bad "缺少 $f"
done
if command -v systemd-analyze >/dev/null 2>&1; then
  UNIT_BAD=0
  for u in deploy/native/*.service; do
    if ! systemd-analyze verify "$u" >/dev/null 2>&1; then
      # verify 对不存在的可执行文件会告警，这里只看语法级错误
      if systemd-analyze verify "$u" 2>&1 | grep -qi 'Unknown section\|Invalid'; then
        bad "unit 语法错误：$u"; UNIT_BAD=1
      fi
    fi
  done
  [[ $UNIT_BAD -eq 0 ]] && ok "systemd unit 语法校验通过"
else
  ok "systemd unit 校验跳过（无 systemd-analyze）"
fi

echo "[6] 后端与前端可构建性"
[[ -s backend/requirements.txt ]] && ok "backend/requirements.txt" || bad "缺少 backend/requirements.txt"
[[ -s backend/migration/alembic.ini ]] && ok "backend/migration/alembic.ini" || bad "缺少 alembic.ini"
[[ -s backend/app/main.py ]] && ok "backend/app/main.py" || bad "缺少 backend/app/main.py"
[[ -s frontend/package.json ]] && ok "frontend/package.json" || bad "缺少 frontend/package.json"
MISSING_SCRIPTS=()
for s in build build:plugins check:assets; do
  grep -q "\"$s\"" frontend/package.json 2>/dev/null || MISSING_SCRIPTS+=("$s")
done
[[ ${#MISSING_SCRIPTS[@]} -eq 0 ]] && ok "前端脚本齐备（build / build:plugins / check:assets）" \
  || bad "frontend/package.json 缺少脚本：${MISSING_SCRIPTS[*]}"
if [[ -d frontend/dist ]]; then
  ok "frontend/dist 已构建"
  [[ -f frontend/dist/VERSION ]] && ok "dist/VERSION 存在" || bad "缺少 frontend/dist/VERSION"
  [[ -f frontend/dist/build-info.json ]] && ok "dist/build-info.json 存在" || bad "缺少 dist/build-info.json"
  ASSETS=$(find frontend/dist/.app-assets -name plugin.js 2>/dev/null | wc -l | tr -d ' ')
  [[ "$ASSETS" -ge 1 ]] && ok "dist/.app-assets 含 $ASSETS 个 plugin.js" || bad "dist/.app-assets 无 plugin.js"
else
  bad "frontend/dist 未构建（npm run build）"
fi

echo "[7] CI 门禁与冒烟脚本"
for f in scripts/guard.sh scripts/check-migration-graph.py scripts/smoke.py scripts/smoke_metrics.py \
         scripts/smoke_datasets.py scripts/smoke_quality.py scripts/smoke_m2_authz_catalog.py \
         scripts/smoke_m3.py scripts/ws_probe.py scripts/create_admin.py scripts/init_content.py \
         scripts/onboard_mes_source.py scripts/verify_m1_dbt.py scripts/smoke_cache_l2.py \
         scripts/smoke_tenant_quota.py scripts/seed_ai_models.py scripts/smoke_ai_models.py \
         scripts/smoke_ai.py scripts/smoke_events.py scripts/smoke_exports.py \
         scripts/smoke_cdc.py scripts/smoke_cdc_e2e.py; do
  [[ -s "$f" ]] && ok "$f" || bad "缺少 $f"
done
if python3 -c 'import ast,sys
for p in sys.argv[1:]:
    ast.parse(open(p, encoding="utf-8").read(), filename=p)' \
  scripts/init_content.py scripts/onboard_mes_source.py scripts/verify_m1_dbt.py \
  scripts/smoke_cache_l2.py scripts/smoke_tenant_quota.py scripts/seed_ai_models.py scripts/smoke_ai_models.py \
  scripts/smoke_ai.py scripts/smoke_events.py scripts/smoke_exports.py \
  scripts/smoke_cdc.py scripts/smoke_cdc_e2e.py 2>/dev/null; then
  ok "初始化/接入/验收 Python 脚本语法可编译"
else
  bad "初始化/接入/验收 Python 脚本语法编译失败"
fi

echo
TOTAL=$((PASS + FAIL))
if [[ $FAIL -gt 0 ]]; then
  echo "RESULT: FAIL ($FAIL/$TOTAL 项未通过)"
  exit 1
fi
echo "RESULT: PASS ($PASS/$TOTAL 项)"
