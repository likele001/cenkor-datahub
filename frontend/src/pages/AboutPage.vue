<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import { listExtensions, type ExtensionItem } from '@/api/extensions'
import { fetchHealth, type HealthData } from '@/api/health'
import { useUserStore } from '@/stores/user'

interface BuildInfo {
  version: string
  frontend_version: string
  built_at: string
  node: string
}

const user = useUserStore()

const build = ref<BuildInfo | null>(null)
const health = ref<HealthData | null>(null)
const extensions = ref<ExtensionItem[]>([])
const error = ref('')

/** CHK-15：仓库 VERSION（= dist/VERSION）、API version、前端构建版本三者一致 */
const versions = computed(() => [
  { label: '前端构建（dist/VERSION）', value: build.value?.version || '—' },
  { label: 'API（/api/v1/health）', value: health.value?.version || '—' },
  { label: '前端包版本（package.json）', value: build.value?.frontend_version || '—' }
])
const consistent = computed(() => {
  const repo = build.value?.version || ''
  const api = health.value?.version || ''
  return Boolean(repo) && repo === api
})

async function load(): Promise<void> {
  error.value = ''
  try {
    const response = await fetch('/build-info.json', { cache: 'no-store' })
    if (response.ok) build.value = (await response.json()) as BuildInfo
  } catch {
    // 老版本构建产物无 build-info.json 时降级为读 VERSION
    try {
      const response = await fetch('/VERSION', { cache: 'no-store' })
      if (response.ok) {
        const text = (await response.text()).trim()
        build.value = { version: text, frontend_version: '', built_at: '', node: '' }
      }
    } catch {
      // 忽略：关于页仍可展示 API 信息
    }
  }
  try {
    health.value = await fetchHealth()
  } catch {
    error.value = '无法获取 API 健康信息'
  }
  if (user.has('datahub:extension:admin')) {
    try {
      const result = await listExtensions()
      extensions.value = result.items
    } catch {
      // 扩展信息为可选展示
    }
  }
}

onMounted(load)
</script>

<template>
  <section class="page">
    <div class="stat-grid">
      <article class="stat-card">
        <span class="stat-label">交付版本</span>
        <strong class="stat-value">{{ build?.version || '—' }}</strong>
        <span class="stat-foot" :class="consistent ? 'text-ok' : 'text-warn'">
          {{ consistent ? 'CHK-15 版本一致' : '版本不一致，请重新构建前端' }}
        </span>
      </article>
      <article class="stat-card">
        <span class="stat-label">运行环境</span>
        <strong class="stat-value">{{ health?.env || '—' }}</strong>
        <span class="stat-foot muted">API {{ health?.status || '不可达' }}</span>
      </article>
      <article class="stat-card">
        <span class="stat-label">API 运行时长</span>
        <strong class="stat-value">{{ Math.floor((health?.uptime_seconds ?? 0) / 60) }} 分</strong>
        <span class="stat-foot muted">自上次启动</span>
      </article>
      <article class="stat-card">
        <span class="stat-label">已加载扩展</span>
        <strong class="stat-value">{{ extensions.filter((e) => e.loaded).length }}</strong>
        <span class="stat-foot muted">共登记 {{ extensions.length }} 个</span>
      </article>
    </div>

    <div class="card">
      <div class="card-head">
        <h2>版本一致性</h2>
        <button class="btn ghost" type="button" @click="load">刷新</button>
      </div>
      <p v-if="error" class="empty">{{ error }}</p>
      <table class="table">
        <thead>
          <tr>
            <th>来源</th>
            <th>版本</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="item in versions" :key="item.label">
            <td>{{ item.label }}</td>
            <td>{{ item.value }}</td>
          </tr>
        </tbody>
      </table>
      <p class="muted small">
        构建时间：{{ build?.built_at || '未知' }}<template v-if="build?.node"> · Node {{ build.node }}</template>
      </p>
    </div>

    <div v-if="extensions.length" class="card">
      <div class="card-head">
        <h2>扩展清单</h2>
      </div>
      <table class="table">
        <thead>
          <tr>
            <th>扩展</th>
            <th>版本</th>
            <th>状态</th>
            <th>依赖</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="item in extensions" :key="item.key">
            <td>{{ item.name }}（{{ item.key }}）</td>
            <td>{{ item.version }}</td>
            <td>{{ item.status }}{{ item.loaded ? ' · 已加载' : '' }}</td>
            <td class="small">{{ item.dependencies.join(', ') || '—' }}</td>
          </tr>
        </tbody>
      </table>
    </div>

    <div class="card">
      <div class="card-head">
        <h2>交付信息</h2>
      </div>
      <table class="table">
        <tbody>
          <tr>
            <td>产品</td>
            <td>Cenkor DataHub · 制造业数据中台</td>
          </tr>
          <tr>
            <td>部署自检</td>
            <td>16 项（CHK-01 ~ CHK-16），详见首页概览</td>
          </tr>
          <tr>
            <td>交付文档</td>
            <td>docs/DEPLOYMENT.md、docs/UPGRADE-ROLLBACK.md、docs/FAQ.md</td>
          </tr>
          <tr>
            <td>当前用户</td>
            <td>{{ user.profile?.username }}（{{ (user.profile?.roles ?? []).join(', ') || '—' }}）</td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>
