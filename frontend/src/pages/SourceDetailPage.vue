<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { RouterLink, useRoute } from 'vue-router'

import { ApiFailure } from '@/api/http'
import { getSource, listSyncRuns, type RunItem, type SourceDetail } from '@/api/sources'

const route = useRoute()
const sourceKey = String(route.params.key ?? '')

const detail = ref<SourceDetail | null>(null)
const loading = ref(true)
const errorMessage = ref('')
const activeJob = ref('')
const runs = ref<RunItem[]>([])
const runsLoading = ref(false)

async function load(): Promise<void> {
  loading.value = true
  errorMessage.value = ''
  try {
    detail.value = await getSource(sourceKey)
    if (detail.value.jobs.length) await selectJob(detail.value.jobs[0].key)
  } catch (error) {
    errorMessage.value = error instanceof ApiFailure ? error.message : '加载数据源失败'
  } finally {
    loading.value = false
  }
}

async function selectJob(key: string): Promise<void> {
  activeJob.value = key
  runsLoading.value = true
  try {
    runs.value = (await listSyncRuns(key, 1, 10)).items
  } catch {
    runs.value = []
  } finally {
    runsLoading.value = false
  }
}

onMounted(load)
</script>

<template>
  <section class="page">
    <div class="card">
      <div class="card-head">
        <h2>{{ detail?.name ?? sourceKey }}</h2>
        <RouterLink to="/source" class="link">返回列表</RouterLink>
      </div>
      <p v-if="errorMessage" class="empty">{{ errorMessage }}</p>
      <p v-else-if="loading" class="empty">加载中…</p>
      <div v-else-if="detail" class="detail-grid">
        <div><span class="muted">Key</span><strong>{{ detail.key }}</strong></div>
        <div><span class="muted">类型</span><strong>{{ detail.source_type }}</strong></div>
        <div><span class="muted">业务域</span><strong>{{ detail.biz_domain }}</strong></div>
        <div><span class="muted">状态</span><strong>{{ detail.status }}</strong></div>
        <div class="span-2">
          <span class="muted">说明</span><strong>{{ detail.description || '—' }}</strong>
        </div>
      </div>
    </div>

    <div class="card">
      <div class="card-head"><h2>连接</h2></div>
      <table class="table">
        <thead>
          <tr>
            <th>名称</th>
            <th>角色</th>
            <th>状态</th>
            <th>凭据</th>
            <th>最近测试</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="conn in detail?.connections ?? []" :key="conn.name">
            <td>{{ conn.name }}</td>
            <td>{{ conn.conn_role }}</td>
            <td>{{ conn.status }}</td>
            <td>{{ conn.has_secret ? '已配置（加密存储）' : '未配置' }}</td>
            <td class="muted">{{ conn.last_tested_at ?? '—' }}</td>
          </tr>
          <tr v-if="!detail?.connections?.length">
            <td colspan="5" class="empty">暂无连接</td>
          </tr>
        </tbody>
      </table>
    </div>

    <div class="card">
      <div class="card-head"><h2>同步任务</h2></div>
      <table class="table">
        <thead>
          <tr>
            <th>Key</th>
            <th>模式</th>
            <th>源表 → 目标表</th>
            <th>调度</th>
            <th>最近状态</th>
            <th class="num">最近运行</th>
            <th></th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="job in detail?.jobs ?? []"
            :key="job.key"
            :class="{ 'row-active': job.key === activeJob }"
          >
            <td>{{ job.key }}</td>
            <td>{{ job.mode }}</td>
            <td class="muted">{{ job.source_table }} → {{ job.target_table }}</td>
            <td><code>{{ job.schedule_cron }}</code></td>
            <td>{{ job.last_status }}</td>
            <td class="muted">{{ job.last_run_at ?? '—' }}</td>
            <td>
              <button class="btn ghost small" type="button" @click="selectJob(job.key)">
                运行历史
              </button>
            </td>
          </tr>
          <tr v-if="!detail?.jobs?.length">
            <td colspan="7" class="empty">暂无同步任务</td>
          </tr>
        </tbody>
      </table>
    </div>

    <div class="card">
      <div class="card-head">
        <h2>运行历史</h2>
        <span class="muted">{{ activeJob || '未选择任务' }}</span>
      </div>
      <table class="table">
        <thead>
          <tr>
            <th class="num">ID</th>
            <th>触发</th>
            <th>状态</th>
            <th>开始</th>
            <th>结束</th>
            <th class="num">读 / 写</th>
            <th>错误</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="run in runs" :key="run.id">
            <td class="num">{{ run.id }}</td>
            <td>{{ run.trigger_type }}</td>
            <td>{{ run.status }}</td>
            <td class="muted">{{ run.started_at ?? '—' }}</td>
            <td class="muted">{{ run.finished_at ?? '—' }}</td>
            <td class="num">{{ run.rows_read }} / {{ run.rows_written }}</td>
            <td class="muted truncate" :title="run.error_msg">{{ run.error_msg || '—' }}</td>
          </tr>
          <tr v-if="runsLoading">
            <td colspan="7" class="empty">加载中…</td>
          </tr>
          <tr v-else-if="!runs.length">
            <td colspan="7" class="empty">暂无运行记录</td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>
