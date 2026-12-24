#!/usr/bin/env bash
# 发布 tag 校验与打标（C-14）：
#   1) 校验 VERSION 语义化版本、CHANGELOG 条目、dist-release/v<version>/SHA256SUMS 与 RELEASE.json；
#   2) 若当前目录是 git 仓库，则创建 annotated tag v<version>（--push 时推送远端）；
#   3) 非 git 目录（离线交付包）则写入/刷新 RELEASE-TAG 与 RELEASE.json 中的 tag 信息并给出提示。
# 用法：bash scripts/release_tag.sh [--push] [--dir dist-release/v0.2.0]
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PUSH=0
REL_DIR=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --push) PUSH=1; shift ;;
    --dir) REL_DIR="${2:?}"; shift 2 ;;
    -h|--help) sed -n '2,9p' "$0"; exit 0 ;;
    *) echo "未知参数: $1" >&2; exit 2 ;;
  esac
done

cd "$ROOT" || exit 2
VERSION="$(tr -d '\r\n' < VERSION)"
TAG="v${VERSION}"
[[ "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "FAIL: VERSION 非语义化版本：$VERSION" >&2; exit 1; }
grep -qE "^## \[${VERSION}\]" CHANGELOG.md || { echo "FAIL: CHANGELOG 缺少 ## [${VERSION}]" >&2; exit 1; }
[[ -n "$REL_DIR" ]] || REL_DIR="$ROOT/dist-release/${TAG}"
[[ -d "$REL_DIR" ]] || { echo "FAIL: 未找到交付包目录 $REL_DIR（先执行 scripts/make_release.sh）" >&2; exit 1; }

echo "== 校验交付包 $REL_DIR =="
[[ -s "$REL_DIR/SHA256SUMS" ]] || { echo "FAIL: 缺少 SHA256SUMS" >&2; exit 1; }
( cd "$REL_DIR" && sha256sum -c SHA256SUMS ) || { echo "FAIL: 交付包 sha256 校验不通过" >&2; exit 1; }
if [[ -f "$REL_DIR/RELEASE.json" ]]; then
  python3 - "$REL_DIR/RELEASE.json" "$VERSION" "$TAG" <<'PY'
import hashlib, json, sys
from pathlib import Path
manifest_path = Path(sys.argv[1])
version, tag = sys.argv[2], sys.argv[3]
data = json.loads(manifest_path.read_text(encoding="utf-8"))
assert data["version"] == version, f"RELEASE.json version={data['version']} != {version}"
assert data["tag"] == tag, f"RELEASE.json tag={data['tag']} != {tag}"
base = manifest_path.parent
for art in data.get("artifacts", []):
    p = base / art["name"]
    assert p.exists(), f"缺少产物 {p.name}"
    sha = hashlib.sha256(p.read_bytes()).hexdigest()
    assert sha == art["sha256"], f"{p.name} sha256 不一致"
print(f"PASS RELEASE.json 校验通过：tag={tag} artifacts={len(data.get('artifacts', []))}")
PY
else
  echo "FAIL: 缺少 RELEASE.json" >&2
  exit 1
fi

if git rev-parse --git-dir >/dev/null 2>&1; then
  if git rev-parse -q --verify "refs/tags/${TAG}" >/dev/null 2>&1; then
    echo "INFO: git tag ${TAG} 已存在"
  else
    git tag -a "$TAG" -m "Release ${VERSION}" || { echo "FAIL: 创建 tag ${TAG} 失败" >&2; exit 1; }
    echo "PASS: 已创建 git tag ${TAG}"
  fi
  if [[ $PUSH -eq 1 ]]; then
    git push origin "$TAG" || { echo "FAIL: 推送 tag ${TAG} 失败" >&2; exit 1; }
    echo "PASS: 已推送 tag ${TAG}"
  else
    echo "提示：推送 tag 请执行 git push origin ${TAG} 或重跑本脚本加 --push"
  fi
else
  printf '%s\n' "$TAG" > "$REL_DIR/RELEASE-TAG"
  echo "PASS: 当前目录不是 git 仓库，已写入 $REL_DIR/RELEASE-TAG=${TAG}"
  echo "提示：在正式 git 仓库中执行本脚本会自动创建 annotated tag ${TAG}"
fi

echo "RESULT: PASS  version=${VERSION} tag=${TAG}"
