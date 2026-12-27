#!/bin/bash
# 把已安装扩展的 frontend/plugin.js 同步进 SPA 静态目录 frontend/dist/.app-assets/
#
# 为什么需要：前端按 /api/ext/enabled 拿到扩展 key 后，用动态 import() 去取
#   /.app-assets/<key>/plugin.js
# 这个目录是构建产物（对应 frontend/scripts/build-plugins.mjs），
# 「安装/启用扩展」只影响后端 /api/ext/enabled 列表，不会自动生成静态文件。
# 不同步就会 404 → 前端报「插件 xxx 加载失败，相关菜单已隐藏」。
#
# 用法：sudo bash scripts/sync_plugin_assets.sh
set -eu

ROOT=${ROOT:-/www/wwwroot/datahub}
ASSETS="$ROOT/frontend/dist/.app-assets"

[ -d "$ROOT/frontend/dist" ] || { echo "dist 不存在，先执行前端构建"; exit 1; }
mkdir -p "$ASSETS"

n=0
for src in "$ROOT"/backend/extensions/*/frontend/plugin.js; do
  [ -f "$src" ] || continue
  key=$(basename "$(dirname "$(dirname "$src")")")
  first=$(head -1 "$src")
  case "$first" in
    "// plugin:$key@"*) ;;
    *) echo "  跳过 $key：首行必须是 // plugin:$key@<version>，实际是 $first"; continue ;;
  esac
  mkdir -p "$ASSETS/$key"
  cp -f "$src" "$ASSETS/$key/plugin.js"
  if [ -d "$(dirname "$src")/assets" ]; then
    mkdir -p "$ASSETS/$key/assets"
    cp -f "$(dirname "$src")"/assets/* "$ASSETS/$key/assets/" 2>/dev/null || true
  fi
  printf '  %-22s %8s bytes  %s\n' "$key" "$(stat -c%s "$ASSETS/$key/plugin.js")" "$first"
  n=$((n + 1))
done

chown -R www:www "$ASSETS" 2>/dev/null || true
echo "已同步 $n 个扩展插件到 $ASSETS"
echo "同步完记得让浏览器强制刷新（Ctrl+Shift+R），旧的 404 会被页面缓存。"
