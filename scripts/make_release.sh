#!/usr/bin/env bash
# 生成交付包（C-14）：按 VERSION 输出到 dist-release/v<version>/
# 产物：源码包 + 宝塔/原生/Docker 部署包 + SHA256SUMS + RELEASE.json + RELEASE.md + CHANGELOG.md。
# 用法：
#   bash scripts/make_release.sh                 # 先校验，再打包
#   bash scripts/make_release.sh --check         # 只做交付物静态校验
#   bash scripts/make_release.sh --out /data/rel # 指定输出目录（默认 dist-release/v<version>）
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT_DIR=""
CHECK_ONLY=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --out) OUT_DIR="${2:?}"; shift 2 ;;
    --check) CHECK_ONLY=1; shift ;;
    -h|--help) sed -n '2,9p' "$0"; exit 0 ;;
    *) echo "未知参数: $1" >&2; exit 2 ;;
  esac
done

cd "$ROOT" || exit 2
VERSION="$(tr -d '\r\n' < VERSION)"
NAME="cenkor-datahub-${VERSION}"
TAG="v${VERSION}"
if [[ -z "$OUT_DIR" ]]; then OUT_DIR="$ROOT/dist-release/${TAG}"; fi
echo "== 交付打包 ==  version=${VERSION}  tag=${TAG}  root=${ROOT}"

# 语义化版本 X.Y.Z
if [[ ! "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  echo "VERSION 不符合语义化版本（X.Y.Z）：$VERSION" >&2
  exit 1
fi
# 当前版本必须在 CHANGELOG 中有对应条目
if ! grep -qE "^## \[${VERSION}\]" CHANGELOG.md; then
  echo "CHANGELOG.md 缺少当前版本条目：## [${VERSION}]" >&2
  exit 1
fi
# 前端构建产物版本必须与仓库 VERSION 一致（CHK-15）
if [[ -f frontend/dist/VERSION ]]; then
  DIST_VER="$(tr -d '\r\n' < frontend/dist/VERSION)"
  if [[ "$DIST_VER" != "$VERSION" ]]; then
    echo "frontend/dist/VERSION=${DIST_VER} 与 VERSION=${VERSION} 不一致，请先重新构建前端（npm run build && npm run build:plugins）" >&2
    exit 1
  fi
fi
if ! bash scripts/delivery_check.sh --root "$ROOT"; then
  echo "交付物静态校验未通过，终止打包（可先修复后重跑）" >&2
  exit 1
fi
if [[ $CHECK_ONLY -eq 1 ]]; then
  echo "--check 模式：仅校验，不打包"
  exit 0
fi

command -v tar >/dev/null 2>&1 || { echo "缺少 tar" >&2; exit 1; }
mkdir -p "$OUT_DIR"
OUT_DIR="$(cd "$OUT_DIR" && pwd)"

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

EXCLUDES=(
  --exclude='./.git' --exclude='./node_modules' --exclude='*/node_modules'
  --exclude='./frontend/dist' --exclude='./data' --exclude='*/__pycache__'
  --exclude='./.venv' --exclude='./dist-release' --exclude='*/.pytest_cache'
  --exclude='./dbt/target' --exclude='./dbt/logs' --exclude='*.pyc'
)

echo "[1/4] 源码包"
tar -czf "$OUT_DIR/${NAME}-src.tar.gz" "${EXCLUDES[@]}" -C "$ROOT" .
echo "      -> ${NAME}-src.tar.gz ($(du -h "$OUT_DIR/${NAME}-src.tar.gz" | cut -f1))"

echo "[2/4] 宝塔部署包"
BT="$TMP/baota/$NAME"
mkdir -p "$BT"
cp -a deploy/baota/. "$BT/" 2>/dev/null || true
cp -a deploy/shared "$BT/shared" 2>/dev/null || true
cp -a deploy/ha "$BT/ha" 2>/dev/null || true
cp -a scripts "$BT/scripts" 2>/dev/null || true
cp -a docs "$BT/docs" 2>/dev/null || true
cp VERSION CHANGELOG.md "$BT/" 2>/dev/null || true
cp -a backend/.env.example "$BT/" 2>/dev/null || true
if [[ -d frontend/dist ]]; then cp -a frontend/dist "$BT/dist"; fi
tar -czf "$OUT_DIR/${NAME}-baota.tar.gz" -C "$TMP/baota" "$NAME"
echo "      -> ${NAME}-baota.tar.gz"

echo "[3/4] Docker 部署包"
DK="$TMP/docker/$NAME"
mkdir -p "$DK"
cp -a deploy/docker/. "$DK/" 2>/dev/null || true
cp -a deploy/shared "$DK/shared" 2>/dev/null || true
cp -a deploy/ha "$DK/ha" 2>/dev/null || true
cp -a deploy/helm "$DK/helm" 2>/dev/null || true
cp -a docs "$DK/docs" 2>/dev/null || true
cp VERSION CHANGELOG.md "$DK/" 2>/dev/null || true
cp -a backend/requirements.txt "$DK/" 2>/dev/null || true
tar -czf "$OUT_DIR/${NAME}-docker.tar.gz" -C "$TMP/docker" "$NAME"
echo "      -> ${NAME}-docker.tar.gz"

echo "[4/4] 原生部署包"
NT="$TMP/native/$NAME"
mkdir -p "$NT"
cp -a deploy/native/. "$NT/" 2>/dev/null || true
cp -a deploy/shared "$NT/shared" 2>/dev/null || true
cp -a deploy/ha "$NT/ha" 2>/dev/null || true
cp -a scripts "$NT/scripts" 2>/dev/null || true
cp -a docs "$NT/docs" 2>/dev/null || true
cp VERSION CHANGELOG.md "$NT/" 2>/dev/null || true
tar -czf "$OUT_DIR/${NAME}-native.tar.gz" -C "$TMP/native" "$NAME"
echo "      -> ${NAME}-native.tar.gz"

cp CHANGELOG.md "$OUT_DIR/CHANGELOG.md"
cp docs/RELEASE.md "$OUT_DIR/RELEASE.md"
cp docs/UPGRADE-ROLLBACK.md "$OUT_DIR/UPGRADE-ROLLBACK.md"

cat > "$OUT_DIR/RELEASE-NOTES.md" <<EOF
# Cenkor DataHub 交付包 ${VERSION}（tag ${TAG}）

| 包 | 内容 | 安装入口 |
|---|---|---|
| ${NAME}-src.tar.gz | 完整源码（不含 node_modules / dist / data） | 见 docs/DEPLOYMENT.md |
| ${NAME}-baota.tar.gz | 宝塔形态：deploy/baota + shared + ha + scripts + docs + 已构建 dist | deploy/baota/README.md |
| ${NAME}-docker.tar.gz | Docker 形态：compose/Dockerfile/nginx + shared + ha + helm + docs | docs/DEPLOYMENT.md 第 3 节 |
| ${NAME}-native.tar.gz | 原生形态：install.sh + units + nginx + shared + ha + scripts | docs/DEPLOYMENT.md 第 4 节 |

## 校验

\`\`\`bash
sha256sum -c SHA256SUMS
\`\`\`

## 安装后必须通过

\`\`\`bash
bash deploy/shared/post-deploy-check.sh --form <baota|docker|native> --url http://<host>
# RESULT: PASS 16/16
\`\`\`

## 文档

- CHANGELOG.md —— 版本变更（本版本条目：## [${VERSION}]）
- docs/RELEASE.md —— 发布流程与分支/标签策略
- docs/UPGRADE-ROLLBACK.md —— 升级/回滚（含演练记录）
- docs/DEPLOYMENT.md —— 三形态安装与验收
- RELEASE.json —— 版本、tag、产物 sha256 清单
EOF

( cd "$OUT_DIR" && sha256sum ./*.tar.gz > SHA256SUMS )
( cd "$OUT_DIR" && sha256sum -c SHA256SUMS >/dev/null ) || { echo "SHA256SUMS 自检失败" >&2; exit 1; }

if command -v python3 >/dev/null 2>&1; then
  python3 - "$OUT_DIR" "$VERSION" "$TAG" <<'PY'
import hashlib
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

out_dir = Path(sys.argv[1])
version, tag = sys.argv[2], sys.argv[3]
artifacts = []
for path in sorted(out_dir.glob("*.tar.gz")):
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    artifacts.append({"name": path.name, "sha256": sha, "size_bytes": path.stat().st_size})
changelog = out_dir / "CHANGELOG.md"
commit = ""
try:
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], stderr=subprocess.DEVNULL, text=True).strip()
except Exception:
    commit = "unversioned"
manifest = {
    "name": "cenkor-datahub",
    "version": version,
    "tag": tag,
    "created_at": datetime.now(timezone.utc).isoformat(),
    "source_commit": commit,
    "changelog": "CHANGELOG.md",
    "changelog_sha256": hashlib.sha256(changelog.read_bytes()).hexdigest() if changelog.exists() else "",
    "checksums_file": "SHA256SUMS",
    "artifacts": artifacts,
}
(out_dir / "RELEASE.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
(out_dir / "RELEASE-TAG").write_text(tag + "\n", encoding="utf-8")
print(f"RELEASE.json 已生成：tag={tag} artifacts={len(artifacts)}")
PY
else
  echo "WARN: 未找到 python3，跳过 RELEASE.json 生成" >&2
fi

echo
echo "== 产物 =="
ls -lh "$OUT_DIR" | sed '1d'
echo
echo "RESULT: PASS  version=${VERSION} tag=${TAG} 输出目录=$OUT_DIR"
