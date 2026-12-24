<script setup lang="ts">
import { onMounted, ref } from 'vue'

import {
  disableExtension,
  enableExtension,
  installExtension,
  listExtensions,
  uninstallExtension,
  type ExtensionItem
} from '@/api/extensions'
import { ApiFailure } from '@/api/http'
import { notify } from '@/stores/notify'
import { useUserStore } from '@/stores/user'

const user = useUserStore()

const items = ref<ExtensionItem[]>([])
const loading = ref(false)
const busyKey = ref('')
const errorMessage = ref('')
const selectedFile = ref<File | null>(null)

async function load(): Promise<void> {
  loading.value = true
  errorMessage.value = ''
  try {
    items.value = (await listExtensions()).items
  } catch (error) {
    errorMessage.value = error instanceof ApiFailure ? error.message : '加载扩展失败'
  } finally {
    loading.value = false
  }
}

async function runAction(key: string, action: () => Promise<unknown>, successText: string): Promise<void> {
  busyKey.value = key
  try {
    await action()
    notify('success', successText)
    await load()
  } catch (error) {
    if (error instanceof ApiFailure) notify('error', error.message, error.traceId)
  } finally {
    busyKey.value = ''
  }
}

function onFileChange(event: Event): void {
  const input = event.target as HTMLInputElement
  selectedFile.value = input.files?.[0] ?? null
}

async function onInstall(): Promise<void> {
  if (!selectedFile.value) {
    notify('error', '请选择扩展 zip 包')
    return
  }
  const file = selectedFile.value
  await runAction('__install__', () => installExtension(file), `扩展 ${file.name} 已安装`)
  selectedFile.value = null
}

onMounted(load)
</script>

<template>
  <section class="page">
    <div class="card">
      <div class="card-head">
        <h2>扩展管理</h2>
        <div class="card-actions">
          <input type="file" accept=".zip" @change="onFileChange" />
          <button
            v-permission="'datahub:extension:admin'"
            class="btn primary"
            type="button"
            :disabled="busyKey === '__install__'"
            @click="onInstall"
          >
            安装
          </button>
          <button class="btn ghost" type="button" @click="load">刷新</button>
        </div>
      </div>

      <p v-if="errorMessage" class="empty">{{ errorMessage }}</p>
      <table v-else class="table">
        <thead>
          <tr>
            <th>Key</th>
            <th>名称</th>
            <th>版本</th>
            <th>状态</th>
            <th>已加载</th>
            <th>权限点</th>
            <th>失败原因</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="item in items" :key="item.key">
            <td>{{ item.key }}</td>
            <td>{{ item.name }}</td>
            <td>{{ item.version }}</td>
            <td>
              <span class="dot" :class="item.status === 'enabled' ? 'dot-ok' : 'dot-off'" />
              {{ item.status }}
            </td>
            <td>{{ item.loaded ? '是' : '否' }}</td>
            <td class="muted">{{ item.permissions.map((p) => p.code).join(', ') || '—' }}</td>
            <td class="muted truncate" :title="item.fail_reason">{{ item.fail_reason || '—' }}</td>
            <td>
              <div class="card-actions">
                <button
                  v-if="item.status !== 'enabled' && user.has('datahub:extension:admin')"
                  class="btn ghost small"
                  type="button"
                  :disabled="busyKey === item.key"
                  @click="runAction(item.key, () => enableExtension(item.key), `${item.key} 已启用`)"
                >
                  启用
                </button>
                <button
                  v-if="item.status === 'enabled' && user.has('datahub:extension:admin')"
                  class="btn ghost small"
                  type="button"
                  :disabled="busyKey === item.key"
                  @click="runAction(item.key, () => disableExtension(item.key), `${item.key} 已停用`)"
                >
                  停用
                </button>
                <button
                  v-if="user.has('datahub:extension:admin')"
                  class="btn danger small"
                  type="button"
                  :disabled="busyKey === item.key"
                  @click="runAction(item.key, () => uninstallExtension(item.key), `${item.key} 已卸载`)"
                >
                  卸载
                </button>
              </div>
            </td>
          </tr>
          <tr v-if="loading">
            <td colspan="8" class="empty">加载中…</td>
          </tr>
          <tr v-else-if="!items.length">
            <td colspan="8" class="empty">尚未安装任何扩展（核心功能可独立运行）</td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>
