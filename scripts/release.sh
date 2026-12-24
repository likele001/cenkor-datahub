#!/usr/bin/env bash
# =============================================================
# Cenkor DataHub · 发版助手（维护者本地/服务器执行）
#
# 作用：统一改写版本单一来源 VERSION，并同步 frontend/package.json 版本与
#       CHANGELOG.md 的新版本条目，避免「版本声明漂移」。
#
# 用法：
#   bash scripts/release.sh 0.2.1
#   bash scripts/release.sh 0.2.1 --notes "修复登录页缓存问题"
#   bash scripts/release.sh patch        # 自动 +补丁位（0.2.0 → 0.2.1）
#   bash scripts/release.sh minor        # 自动 +次版本（0.2.0 → 0.3.0）
#   bash scripts/release.sh check        # 只检查 VERSION / package.json / CHANGELOG 是否一致
#
# 发版顺序（与 docs/RELEASE.md 一致）：
#   bash scripts/release.sh <版本> --notes "..."
#   bash scripts/make_release.sh
#   git add -A && git commit -m 'release: v<版本>'
#   git tag v<版本> && git push --follow-tags
# =============================================================
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

CUR="$(tr -d ' \r\n' < VERSION 2>/dev/null || echo 0.0.0)"
TARGET="${1:-}"
[ -n "$TARGET" ] || { echo "用法: bash scripts/release.sh <版本|patch|minor|major|check> [--notes \"...\"] [--date YYYY-MM-DD]"; exit 1; }
shift || true

NOTES=""
REL_DATE=""
while [ $# -gt 0 ]; do
  case "$1" in
    --notes) NOTES="${2:-}"; [ $# -ge 2 ] && shift ;;
    --date) REL_DATE="${2:-}"; [ $# -ge 2 ] && shift ;;
    "") ;;
    *) echo "忽略未知参数：$1" ;;
  esac
  shift
done
[ -n "$REL_DATE" ] || REL_DATE="$(date +%Y-%m-%d)"

PKG_VER="$(python3 -c 'import json;print(json.load(open("frontend/package.json",encoding="utf-8")).get("version","").strip())' 2>/dev/null || echo "")"

run_check() {
  local ok=0
  echo "VERSION            : $CUR"
  echo "frontend/package   : ${PKG_VER:-（缺失）}"
  if [ -z "$PKG_VER" ] || [ "$PKG_VER" != "$CUR" ]; then
    echo "✗ 版本漂移：VERSION=$CUR 但 frontend/package.json=${PKG_VER:-缺失}"
    ok=1
  fi
  if ! grep -qE "^## \[${CUR}\]" CHANGELOG.md 2>/dev/null; then
    echo "✗ CHANGELOG.md 缺少条目：## [${CUR}]"
    ok=1
  fi
  if [ "$ok" -eq 0 ]; then
    echo "✓ 版本声明一致：$CUR"
  fi
  return "$ok"
}

if [ "$TARGET" = "check" ]; then
  run_check
  exit $?
fi

bump() {
  local mode="$1" IFS='.'; set -- $CUR
  case "$mode" in
    patch) echo "$1.$2.$(( ${3%%-*} + 1 ))" ;;
    minor) echo "$1.$(( $2 + 1 )).0" ;;
    major) echo "$(( $1 + 1 )).0.0" ;;
  esac
}

case "$TARGET" in
  patch|minor|major) NEW="$(bump "$TARGET")" ;;
  *)                 NEW="$TARGET" ;;
esac

echo "$NEW" | grep -Eq '^[0-9]+\.[0-9]+\.[0-9]+$' || { echo "✗ 版本号格式应为 x.y.z（当前：$NEW）"; exit 1; }

# 1) VERSION
if [ "$NEW" != "$CUR" ]; then
  echo "▸ 版本 bump：$CUR → $NEW"
  printf '%s\n' "$NEW" > VERSION
  WROTE="$(tr -d ' \r\n' < VERSION)"
  [ "$WROTE" = "$NEW" ] || { echo "✗ VERSION 写入后读回不一致：$WROTE"; exit 1; }
else
  echo "▸ 版本未变化：$NEW"
fi

# 2) frontend/package.json（及 package-lock 顶层 version）
python3 - "$NEW" <<'PY'
import json, sys
from pathlib import Path
ver = sys.argv[1]
p = Path("frontend/package.json")
d = json.loads(p.read_text(encoding="utf-8"))
if d.get("version") != ver:
    d["version"] = ver
    p.write_text(json.dumps(d, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"  frontend/package.json version -> {ver}")
lp = Path("frontend/package-lock.json")
if lp.exists():
    ld = json.loads(lp.read_text(encoding="utf-8"))
    changed = False
    if ld.get("version") != ver:
        ld["version"] = ver
        changed = True
    pkgs = ld.get("packages")
    if isinstance(pkgs, dict) and isinstance(pkgs.get(""), dict) and pkgs[""].get("version") != ver:
        pkgs[""]["version"] = ver
        changed = True
    if changed:
        lp.write_text(json.dumps(ld, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"  frontend/package-lock.json version -> {ver}")
PY

# 3) CHANGELOG.md：缺少新版本条目时插入（有 --notes 就写入正文）
if grep -qE "^## \[${NEW}\]" CHANGELOG.md; then
  echo "▸ CHANGELOG.md 已存在 ## [${NEW}]，保持原内容"
else
  python3 - "$NEW" "$REL_DATE" "$NOTES" <<'PY'
import sys
from pathlib import Path
ver, day, notes = sys.argv[1:4]
p = Path("CHANGELOG.md")
text = p.read_text(encoding="utf-8")
body = notes.strip() if notes.strip() else "（待补充本版本变更说明）"
section = f"## [{ver}] - {day}\n\n{body}\n\n"
if text.startswith("# Changelog"):
    head, _, rest = text.partition("\n")
    new = head + "\n\n" + section + rest.lstrip("\n")
else:
    new = "# Changelog\n\n" + section + text
p.write_text(new, encoding="utf-8")
print(f"  CHANGELOG.md 新增 ## [{ver}] - {day}")
PY
fi

echo ""
echo "✓ 版本已就绪：$NEW"
echo "下一步："
echo "  1) 补全/检查 CHANGELOG.md 与版本声明：bash scripts/release.sh check"
echo "  2) 本地门禁：bash scripts/guard.sh && python3 scripts/check-migration-graph.py --core"
echo "  3) 生成交付包：bash scripts/make_release.sh"
echo "  4) 提交并打 tag：git add -A && git commit -m 'release: v${NEW}' && git tag v${NEW} && git push --follow-tags"
