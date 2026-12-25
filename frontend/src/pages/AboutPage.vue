<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { RouterLink } from 'vue-router'

import { listExtensions, type ExtensionItem } from '@/api/extensions'
import { fetchHealth, type HealthData } from '@/api/health'
import DhButton from '@/components/ui/DhButton.vue'
import DhCode from '@/components/ui/DhCode.vue'
import DhIcon from '@/components/ui/DhIcon.vue'
import DhKpiCard from '@/components/ui/DhKpiCard.vue'
import DhSkeleton from '@/components/ui/DhSkeleton.vue'
import DhStatusBadge from '@/components/ui/DhStatusBadge.vue'
import DhTable from '@/components/ui/DhTable.vue'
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
const loading = ref(false)
const loaded = ref(false)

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
const loadedCount = computed(() => extensions.value.filter((e) => e.loaded).length)
const roleText = computed(() => (user.profile?.roles ?? []).join(', ') || '—')

async function load(): Promise<void> {
  loading.value = true
  error.value = ''
  try {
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
  } finally {
    loading.value = false
    loaded.value = true
  }
}

onMounted(load)
</script>

<template>
  <section class="page">
    <div class="page-head">
      <div>
        <h1>关于</h1>
        <p>交付版本、运行环境与构建信息；版本一致性依据 CHK-15 校验。</p>
      </div>
    </div>

    <div class="stat-grid">
      <DhKpiCard label="交付版本" :value="build?.version || '—'">
        <span :class="consistent ? 'text-ok' : 'text-warn'">
          {{ consistent ? 'CHK-15 版本一致' : '版本不一致，请重新构建前端' }}
        </span>
      </DhKpiCard>
      <DhKpiCard label="运行环境" :value="health?.env || '—'" :foot="`API ${health?.status || '不可达'}`" />
      <DhKpiCard
        label="API 运行时长"
        :value="`${Math.floor((health?.uptime_seconds ?? 0) / 60)} 分`"
        foot="自上次启动"
      />
      <DhKpiCard
        label="已加载扩展"
        :value="loadedCount"
        :foot="`共登记 ${extensions.length} 个`"
      />
    </div>

    <div class="card">
      <div class="card-head">
        <h2>版本一致性</h2>
        <div class="card-actions">
          <DhButton icon="refresh" :loading="loading" @click="load">刷新</DhButton>
        </div>
      </div>

      <div v-if="error" class="dh-banner dh-banner--danger dh-mb-4" role="alert">
        <DhIcon name="alert" :size="16" />
        <div class="dh-banner__body">{{ error }}</div>
      </div>

      <DhSkeleton v-if="loading && !loaded" variant="table" :rows="3" :delay="0" />

      <DhTable v-else label="版本一致性核对">
        <table class="table">
          <thead>
            <tr>
              <th scope="col">来源</th>
              <th scope="col">版本</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="item in versions" :key="item.label">
              <td>{{ item.label }}</td>
              <td><DhCode>{{ item.value }}</DhCode></td>
            </tr>
          </tbody>
        </table>
      </DhTable>

      <p class="muted small dh-about-foot">
        构建时间：{{ build?.built_at || '未知' }}<template v-if="build?.node"> · Node {{ build.node }}</template>
      </p>
    </div>

    <div v-if="extensions.length" class="card">
      <div class="card-head">
        <h2>扩展清单</h2>
      </div>
      <DhTable label="扩展清单">
        <table class="table">
          <thead>
            <tr>
              <th scope="col">扩展</th>
              <th scope="col">版本</th>
              <th scope="col">状态</th>
              <th scope="col">依赖</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="item in extensions" :key="item.key">
              <td>
                {{ item.name }}
                <DhCode>{{ item.key }}</DhCode>
              </td>
              <td><DhCode>{{ item.version }}</DhCode></td>
              <td>
                <span class="dh-about-badges">
                  <DhStatusBadge :tone="item.status === 'enabled' ? 'ok' : 'neutral'" dot>
                    {{ item.status }}
                  </DhStatusBadge>
                  <DhStatusBadge v-if="item.loaded" tone="info" dot>已加载</DhStatusBadge>
                </span>
              </td>
              <td class="small muted">{{ item.dependencies.join(', ') || '—' }}</td>
            </tr>
          </tbody>
        </table>
      </DhTable>
    </div>

    <div class="card">
      <div class="card-head">
        <h2>交付信息</h2>
      </div>
      <dl class="dh-def">
        <dt>产品</dt>
        <dd>Cenkor DataHub · 制造业数据中台</dd>

        <dt>部署自检</dt>
        <dd>
          16 项（CHK-01 ~ CHK-16），<RouterLink to="/" class="link">查看首页概览</RouterLink>
        </dd>

        <dt>交付文档</dt>
        <dd>
          <DhCode>docs/DEPLOYMENT.md</DhCode>、<DhCode>docs/UPGRADE-ROLLBACK.md</DhCode>、<DhCode>docs/FAQ.md</DhCode>
        </dd>

        <dt>当前用户</dt>
        <dd>
          {{ user.profile?.username }}（{{ roleText }}）
        </dd>
      </dl>
    </div>
  </section>
</template>

<style scoped>
.dh-mb-4 {
  margin-bottom: var(--dh-space-4);
}

.dh-about-foot {
  margin: var(--dh-space-3) 0 0;
}

.dh-about-badges {
  display: inline-flex;
  flex-wrap: wrap;
  gap: 4px;
}
</style>
