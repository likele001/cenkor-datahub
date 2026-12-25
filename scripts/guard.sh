#!/usr/bin/env bash
# Cenkor DataHub 开源仓 CI 门禁（G1~G7，见 datahub-design/10 第 6.3 节）
# 用法：bash scripts/guard.sh [repo_root]
set -u

ROOT="${1:-$(cd "$(dirname "$0")/.." && pwd)}"
cd "$ROOT" || exit 1
FAILED=0

fail() { echo "FAIL [$1] $2"; FAILED=1; }
pass() { echo "PASS [$1] $2"; }

if git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  TRACKED="$(git ls-files)"
else
  TRACKED="$(find . -type f \
    -not -path './.git/*' \
    -not -path './frontend/node_modules/*' \
    -not -path './frontend/dist/*' \
    -not -path './backend/extensions/*' \
    -not -path './.venv/*' \
    -not -path './.tmp/*' | sed 's|^\./||')"
fi

# G1 闭源表名出现在开源迁移
G1_HITS="$(grep -rEn "metric_version|lineage_edge|quality_rule|dataset_version_pin|dashboard_version|user_dimension_scope|column_mask_rule" backend/migration/versions --include='*.py' 2>/dev/null || true)"
if [ -n "$G1_HITS" ]; then fail G1 "开源迁移出现闭源表名：$G1_HITS"; else pass G1 "开源迁移未引用闭源表"; fi

# G2 闭源目录被提交
G2_HITS="$(printf '%s\n' "$TRACKED" | grep -E "(metric-engine|governance|dashboard-studio|manufacturing-metrics|ai-query|data-service|enterprise)/" || true)"
if [ -n "$G2_HITS" ]; then fail G2 "开源仓出现闭源目录文件：$G2_HITS"; else pass G2 "未提交闭源扩展目录"; fi

# G3 指标 YAML 被提交
G3_HITS="$(printf '%s\n' "$TRACKED" | grep -E "(^|/)metrics/.*\.yaml$" || true)"
if [ -n "$G3_HITS" ]; then fail G3 "开源仓出现指标 YAML：$G3_HITS"; else pass G3 "未提交指标 YAML"; fi

# G4 核心引用闭源包
G4_HITS="$(grep -rEn "from (metric_engine|governance|dashboard_studio)|import (metric_engine|governance|dashboard_studio)" backend/app --include='*.py' 2>/dev/null || true)"
if [ -n "$G4_HITS" ]; then fail G4 "核心代码引用闭源包：$G4_HITS"; else pass G4 "核心未引用闭源包"; fi

# G5 前端改闭源产物（允许白名单 P0 骨架 frontend/src/pages/metric）
G5_HITS="$(printf '%s\n' "$TRACKED" | grep -E "^frontend/src/(metric|studio|governance)/|^frontend/src/pages/(studio|governance)/" || true)"
if [ -n "$G5_HITS" ]; then fail G5 "前端出现闭源页面目录：$G5_HITS"; else pass G5 "前端未出现闭源页面目录"; fi

# G6 迁移图断链
if command -v python3 >/dev/null 2>&1; then PY=python3; else PY=python; fi
if G6_OUT="$($PY scripts/check-migration-graph.py --tracked-only 2>&1)"; then
  pass G6 "$G6_OUT"
else
  fail G6 "迁移图校验失败：$G6_OUT"
fi

# G7 核心依赖泄漏
G7_HITS="$(grep -Ein "metric-engine|governance|dashboard-studio|manufacturing-metrics|ai-query|data-service|enterprise" backend/requirements.txt 2>/dev/null || true)"
if [ -n "$G7_HITS" ]; then fail G7 "requirements.txt 出现闭源依赖：$G7_HITS"; else pass G7 "核心依赖无闭源包"; fi

# G8 P1 核心模块与冒烟/种子脚本存在且语法可解析（不启动服务、不写 __pycache__）
G8_FILES="backend/app/models/ai_model.py backend/app/services/ai_registry.py backend/app/services/ai_client.py backend/app/services/ai_metering.py backend/app/api/v1/ai_models.py backend/app/api/v1/ai_usage.py backend/app/core/cache_l2.py scripts/seed_ai_models.py scripts/smoke_ai_models.py scripts/smoke_ai.py scripts/smoke_cache_l2.py scripts/smoke_tenant_quota.py backend/app/models/event.py backend/app/services/event_bus.py backend/app/services/event_delivery.py backend/app/api/v1/events.py scripts/smoke_events.py backend/app/models/export.py backend/app/services/export_runner.py backend/app/services/export_service.py backend/app/api/v1/exports.py scripts/smoke_exports.py backend/app/cdc/state.py backend/app/cdc/batch.py backend/app/cdc/ads_refresh.py backend/app/cdc/listener.py backend/app/models/cdc.py backend/app/api/v1/cdc.py scripts/smoke_cdc.py scripts/smoke_cdc_e2e.py"
G8_MISSING=""
for f in $G8_FILES; do
  if [ ! -s "$f" ]; then
    G8_MISSING="$G8_MISSING $f"
  fi
done
if [ -n "$G8_MISSING" ]; then
  fail G8 "缺少或未跟踪的 P1 核心/冒烟文件：$G8_MISSING"
elif $PY -c 'import ast,sys
for p in sys.argv[1:]:
    ast.parse(open(p, encoding="utf-8").read(), filename=p)' $G8_FILES 2>/dev/null; then
  pass G8 "P1 核心模块与冒烟脚本齐备且语法通过"
else
  fail G8 "P1 核心模块/冒烟脚本 Python 语法解析失败"
fi

if [ "$FAILED" -eq 0 ]; then
  echo "GUARD PASS"
  exit 0
fi
echo "GUARD FAIL"
exit 1
