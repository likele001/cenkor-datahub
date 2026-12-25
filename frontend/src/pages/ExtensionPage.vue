<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  disableExtension,
  enableExtension,
  installExtension,
  listExtensions,
  uninstallExtension,
  type ExtensionItem
} from '@/api/extensions'
import { ApiFailure } from '@/api/http'
import DhButton from '@/components/ui/DhButton.vue'
import DhCode from '@/components/ui/DhCode.vue'
import DhConfirm from '@/components/ui/DhConfirm.vue'
import DhEmpty from '@/components/ui/DhEmpty.vue'
import DhSkeleton from '@/components/ui/DhSkeleton.vue'
import DhStatusBadge from '@/components/ui/DhStatusBadge.vue'
import DhTable from '@/components/ui/DhTable.vue'
import { notify } from '@/stores/notify'
import { useUserStore } from '@/stores/user'

const user = useUserStore()
const canAdmin = computed(() => user.has('datahub:extension:admin'))

const items = ref<ExtensionItem[]>([])
const loading = ref(false)
const loaded = ref(false)
const busyKey = ref('')
const busyKind = ref('')
const errorMessage = ref('')
const selectedFile = ref<File | null>(null)
const fileInput = ref<HTMLInputElement | null>(null)
const confirmOpen = ref(false)
const uninstallTarget = ref<ExtensionItem | null>(null)

async function load(): Promise<void> {
  loading.value = true
  errorMessage.value = ''
  try {
    items.value = (await listExtensions()).items
  } catch (error) {
    errorMessage.value = error instanceof ApiFailure ? error.message : '加载扩展失败'
  } finally {
    loading.value = false
    loaded.value = true
  }
}

async function runAction(
  kind: 'install' | 'enable' | 'disable' | 'uninstall',
  key: string,
  action: () => Promise<unknown>,
  successText: string
): Promise<void> {
  busyKey.value = key
  busyKind.value = kind
  try {
    await action()
    notify('success', successText)
    await load()
  } catch (error) {
    if (error instanceof ApiFailure) notify('error', error.message, error.traceId)
  } finally {
    busyKey.value = ''
    busyKind.value = ''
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
  await runAction('install', '__install__', () => installExtension(file), `扩展 ${file.name} 已安装`)
  selectedFile.value = null
  if (fileInput.value) fileInput.value.value = ''
}

function askUninstall(item: ExtensionItem): void {
  uninstallTarget.value = item
  confirmOpen.value = true
}

async function confirmUninstall(): Promise<void> {
  const target = uninstallTarget.value
  if (!target) return
  await runAction('uninstall', target.key, () => uninstallExtension(target.key), `${target.key} 已卸载`)
  confirmOpen.value = false
  uninstallTarget.value = null
}

onMounted(load)
</script>

<template>
  <section class="page">
    <div class="page-head">
      <div>
        <h1>扩展管理</h1>
        <p>安装、启用/停用与卸载扩展包；核心功能可独立运行，停用扩展不影响其余模块。</p>
      </div>
    </div>

    <div class="card">
      <div class="card-head">
        <h2>已安装扩展</h2>
        <div class="card-actions">
          <template v-if="canAdmin">
            <input
              ref="fileInput"
              class="dh-file-input"
              type="file"
              accept=".zip"
              aria-label="选择扩展 zip 包"
              @change="onFileChange"
            />
            <DhButton
              variant="primary"
              icon="upload"
              :loading="busyKey === '__install__'"
              @click="onInstall"
            >
              安装
            </DhButton>
          </template>
          <DhButton icon="refresh" :loading="loading" @click="load">刷新</DhButton>
        </div>
      </div>

      <DhSkeleton v-if="loading && !loaded" variant="table" :rows="7" :delay="0" />

      <div v-else-if="errorMessage && !loaded" class="dh-empty-wrap">
        <DhEmpty title="扩展列表加载失败" :description="errorMessage">
          <DhButton icon="refresh" @click="load">重试</DhButton>
        </DhEmpty>
      </div>

      <template v-else>
        <div v-if="errorMessage" class="dh-banner dh-banner--danger dh-mb-4" role="alert">
          <div class="dh-banner__body">{{ errorMessage }}</div>
          <div class="dh-banner__actions">
            <DhButton size="sm" @click="load">重试</DhButton>
          </div>
        </div>

        <DhTable v-if="items.length" label="已安装扩展列表">
          <table class="table dh-table-wide">
            <thead>
              <tr>
                <th scope="col">Key</th>
                <th scope="col">名称</th>
                <th scope="col">版本</th>
                <th scope="col">状态</th>
                <th scope="col">已加载</th>
                <th scope="col">权限点</th>
                <th scope="col">失败原因</th>
                <th v-if="canAdmin" scope="col">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="item in items" :key="item.key">
                <td><DhCode>{{ item.key }}</DhCode></td>
                <td>{{ item.name }}</td>
                <td><DhCode>{{ item.version }}</DhCode></td>
                <td>
                  <DhStatusBadge :tone="item.status === 'enabled' ? 'ok' : 'neutral'" dot>
                    {{ item.status }}
                  </DhStatusBadge>
                </td>
                <td>
                  <DhStatusBadge :tone="item.loaded ? 'info' : 'neutral'" dot>
                    {{ item.loaded ? '已加载' : '未加载' }}
                  </DhStatusBadge>
                </td>
                <td class="muted small wrap">
                  {{ item.permissions.map((p) => p.code).join(', ') || '—' }}
                </td>
                <td class="muted truncate" :title="item.fail_reason">{{ item.fail_reason || '—' }}</td>
                <td v-if="canAdmin">
                  <div class="card-actions dh-ext-actions">
                    <DhButton
                      v-if="item.status !== 'enabled'"
                      size="sm"
                      icon="play"
                      :loading="busyKey === item.key && busyKind === 'enable'"
                      :disabled="busyKey === item.key"
                      @click="runAction('enable', item.key, () => enableExtension(item.key), `${item.key} 已启用`)"
                    >
                      启用
                    </DhButton>
                    <DhButton
                      v-if="item.status === 'enabled'"
                      size="sm"
                      icon="pause"
                      :loading="busyKey === item.key && busyKind === 'disable'"
                      :disabled="busyKey === item.key"
                      @click="runAction('disable', item.key, () => disableExtension(item.key), `${item.key} 已停用`)"
                    >
                      停用
                    </DhButton>
                    <DhButton
                      size="sm"
                      variant="danger"
                      icon="trash"
                      :loading="busyKey === item.key && busyKind === 'uninstall'"
                      :disabled="busyKey === item.key"
                      @click="askUninstall(item)"
                    >
                      卸载
                    </DhButton>
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
        </DhTable>

        <DhEmpty
          v-else
          title="尚未安装任何扩展"
          description="核心功能可独立运行；管理员可上传扩展 zip 包进行安装。"
        />
      </template>
    </div>

    <DhConfirm
      v-model="confirmOpen"
      title="卸载扩展"
      danger
      confirm-text="卸载"
      :loading="Boolean(uninstallTarget) && busyKey === uninstallTarget?.key"
      @confirm="confirmUninstall"
    >
      确认卸载扩展「{{ uninstallTarget?.name }}」（{{ uninstallTarget?.key }} @
      {{ uninstallTarget?.version }}）？卸载后其菜单、权限点与插件文件将被移除，操作不可撤销。
    </DhConfirm>
  </section>
</template>

<style scoped>
.dh-empty-wrap {
  padding: var(--dh-space-4) 0;
}

.dh-mb-4 {
  margin-bottom: var(--dh-space-4);
}

.dh-ext-actions {
  flex-wrap: nowrap;
}
</style>
