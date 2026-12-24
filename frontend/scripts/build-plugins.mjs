#!/usr/bin/env node
// 生成/收集插件资源：
//   1) 始终产出 dist/.app-assets/core/plugin.js（宿主占位，保证 CHK-11 在零扩展时仍可断言）
//   2) 若存在 frontend/plugins/<key>/plugin.js（闭源扩展构建产物），复制到 dist/.app-assets/<key>/
// 首行必须是 // plugin:<key>@<version>（10 篇第 6.4 节 P2）。
import { copyFileSync, existsSync, mkdirSync, readFileSync, readdirSync, statSync, writeFileSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const frontendDir = resolve(here, '..')
const repoRoot = resolve(frontendDir, '..')
const distDir = resolve(frontendDir, 'dist')
const assetsDir = resolve(distDir, '.app-assets')
const pluginsDir = resolve(frontendDir, 'plugins')

const version = readFileSync(resolve(repoRoot, 'VERSION'), 'utf8').trim()

function writeCorePlaceholder() {
  const target = join(assetsDir, 'core')
  mkdirSync(target, { recursive: true })
  const code = [
    `// plugin:core@${version}`,
    '// 由 frontend/scripts/build-plugins.mjs 生成；宿主内置菜单不依赖此文件，',
    '// 仅用于 CHK-11 的 /.app-assets/<key>/plugin.js 可达性断言。',
    'export default function register() {',
    '  /* 核心功能全部由 frontend/src 提供，此处不注册任何内容 */',
    '}',
    ''
  ].join('\n')
  writeFileSync(join(target, 'plugin.js'), code, 'utf8')
  return ['core']
}

function copyPluginDir(key, dir) {
  const source = join(dir, 'plugin.js')
  if (!existsSync(source)) {
    console.warn(`[plugins] 跳过 ${key}：缺少 plugin.js`)
    return false
  }
  const firstLine = readFileSync(source, 'utf8').split('\n')[0]
  if (!firstLine.startsWith(`// plugin:${key}@`)) {
    console.error(`[plugins] ${key} 的 plugin.js 首行必须是 // plugin:${key}@<version>`)
    process.exit(1)
  }
  mkdirSync(join(assetsDir, key), { recursive: true })
  copyFileSync(source, join(assetsDir, key, 'plugin.js'))
  const assetsSource = join(dir, 'assets')
  if (existsSync(assetsSource) && statSync(assetsSource).isDirectory()) {
    const assetsTarget = join(assetsDir, key, 'assets')
    mkdirSync(assetsTarget, { recursive: true })
    for (const file of readdirSync(assetsSource)) {
      copyFileSync(join(assetsSource, file), join(assetsTarget, file))
    }
  }
  return true
}

function collectExtensionPlugins() {
  const keys = []
  const seen = new Set()
  // 1) 源码目录 frontend/plugins/<key>/plugin.js
  if (existsSync(pluginsDir)) {
    for (const entry of readdirSync(pluginsDir)) {
      const dir = join(pluginsDir, entry)
      if (!statSync(dir).isDirectory()) continue
      if (copyPluginDir(entry, dir)) {
        keys.push(entry)
        seen.add(entry)
      }
    }
  }
  // 2) 已安装扩展 backend/extensions/<key>/frontend/plugin.js
  const installedDir = resolve(frontendDir, '..', 'backend', 'extensions')
  if (existsSync(installedDir)) {
    for (const entry of readdirSync(installedDir)) {
      if (seen.has(entry)) continue
      const dir = join(installedDir, entry, 'frontend')
      if (!existsSync(dir) || !statSync(dir).isDirectory()) continue
      if (copyPluginDir(entry, dir)) {
        keys.push(entry)
        seen.add(entry)
      }
    }
  }
  return keys
}

if (!existsSync(distDir)) {
  console.error('[plugins] dist 不存在，请先执行 npm run build')
  process.exit(1)
}

mkdirSync(assetsDir, { recursive: true })
const keys = [...writeCorePlaceholder(), ...collectExtensionPlugins()]
console.log(`[plugins] 已生成 .app-assets：${keys.join(', ')}（版本 ${version}）`)
