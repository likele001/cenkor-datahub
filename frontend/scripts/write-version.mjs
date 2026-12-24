#!/usr/bin/env node
// 构建后写入 dist/VERSION 与 dist/build-info.json：CHK-15 要求「仓库 VERSION / API / 前端 dist」三者一致。
import { existsSync, readFileSync, writeFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const frontendDir = resolve(here, '..')
const repoRoot = resolve(frontendDir, '..')
const versionFile = resolve(repoRoot, 'VERSION')
const distDir = resolve(frontendDir, 'dist')

if (!existsSync(versionFile)) {
  console.error(`[version] 缺少 VERSION 文件：${versionFile}`)
  process.exit(1)
}
if (!existsSync(distDir)) {
  console.error('[version] dist 不存在，请先执行 vite build')
  process.exit(1)
}

const version = readFileSync(versionFile, 'utf8').trim()
writeFileSync(resolve(distDir, 'VERSION'), `${version}\n`, 'utf8')

// 构建元信息供「关于」页展示；不含任何敏感内容
const pkg = JSON.parse(readFileSync(resolve(frontendDir, 'package.json'), 'utf8'))
writeFileSync(
  resolve(distDir, 'build-info.json'),
  `${JSON.stringify(
    {
      version,
      frontend_version: pkg.version ?? '',
      built_at: new Date().toISOString(),
      node: process.version
    },
    null,
    2
  )}\n`,
  'utf8'
)
console.log(`[version] dist/VERSION = ${version}，已写入 dist/build-info.json`)
