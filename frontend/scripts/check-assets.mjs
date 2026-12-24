#!/usr/bin/env node
// 校验插件资源（09 篇第 8 节 / FE-7）：
//   本地模式：dist/.app-assets/<key>/plugin.js 首行含 // plugin:<key>@<version>
//   线上模式：npm run check:assets -- --url https://datahub.example.com
//             断言 Nginx 返回 200 且不是 SPA 兜底的 HTML（^~ 缺失时会命中 index.html）
import { existsSync, readdirSync, readFileSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const frontendDir = resolve(here, '..')
const repoRoot = resolve(frontendDir, '..')
const distDir = resolve(frontendDir, 'dist')
const assetsDir = resolve(distDir, '.app-assets')

const version = readFileSync(resolve(repoRoot, 'VERSION'), 'utf8').trim()

// 兼容三种写法：--url http://h / --url=http://h / 位置参数 http://h
let remoteBase = ''
const args = process.argv.slice(2)
for (let i = 0; i < args.length; i += 1) {
  const arg = args[i]
  if (arg === '--url') {
    remoteBase = String(args[i + 1] ?? '')
    i += 1
  } else if (arg.startsWith('--url=')) {
    remoteBase = arg.slice('--url='.length)
  } else if (!arg.startsWith('-') && !remoteBase) {
    remoteBase = arg
  }
}
remoteBase = remoteBase.replace(/\/$/, '')

if (!existsSync(assetsDir)) {
  console.error('[check:assets] 缺少 dist/.app-assets，请先执行 npm run build && npm run build:plugins')
  process.exit(1)
}

const keys = readdirSync(assetsDir).filter((key) => {
  try {
    return existsSync(join(assetsDir, key, 'plugin.js'))
  } catch {
    return false
  }
})

if (!keys.length) {
  console.error('[check:assets] .app-assets 下没有任何 plugin.js')
  process.exit(1)
}

const failures = []

for (const key of keys) {
  const localPath = join(assetsDir, key, 'plugin.js')
  const firstLine = readFileSync(localPath, 'utf8').split('\n')[0]
  if (!firstLine.startsWith(`// plugin:${key}@`)) {
    failures.push(`${key}: 首行缺少 // plugin:${key}@<version>`)
  } else if (!/^\/\/ plugin:[a-z0-9-]+@\d+\.\d+\.\d+$/.test(firstLine)) {
    // 插件版本号取扩展自身版本（如 1.0.0），与宿主 VERSION 解耦
    failures.push(`${key}: 首行版本格式非法（需为 // plugin:<key>@<x.y.z>）→ ${firstLine}`)
  }

  if (remoteBase) {
    const url = `${remoteBase}/.app-assets/${key}/plugin.js`
    try {
      const response = await fetch(url)
      const text = await response.text()
      if (response.status !== 200) {
        failures.push(`${key}: ${url} 返回 ${response.status}`)
      } else if (/^\s*<(!doctype|html)/i.test(text)) {
        failures.push(`${key}: ${url} 返回 HTML（Nginx 缺少 ^~ /.app-assets/ 配置）`)
      } else if (!text.startsWith(`// plugin:${key}@`)) {
        failures.push(`${key}: ${url} 首行不是插件版本注释`)
      }
    } catch (error) {
      failures.push(`${key}: ${url} 请求失败 → ${error instanceof Error ? error.message : error}`)
    }
  }
}

if (failures.length) {
  for (const item of failures) console.error(`[check:assets] FAIL ${item}`)
  process.exit(1)
}

console.log(
  `[check:assets] PASS keys=${keys.join(',')} version=${version}${remoteBase ? ` url=${remoteBase}` : ''}`
)
