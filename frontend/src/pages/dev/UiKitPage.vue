<script setup lang="ts">
import { reactive, ref } from 'vue'

import DhButton from '@/components/ui/DhButton.vue'
import DhCard from '@/components/ui/DhCard.vue'
import DhCode from '@/components/ui/DhCode.vue'
import DhConfirm from '@/components/ui/DhConfirm.vue'
import DhCopyButton from '@/components/ui/DhCopyButton.vue'
import DhDrawer from '@/components/ui/DhDrawer.vue'
import DhDropdown from '@/components/ui/DhDropdown.vue'
import DhEmpty from '@/components/ui/DhEmpty.vue'
import DhField from '@/components/ui/DhField.vue'
import DhIconButton from '@/components/ui/DhIconButton.vue'
import DhInput from '@/components/ui/DhInput.vue'
import DhKpiCard from '@/components/ui/DhKpiCard.vue'
import DhModal from '@/components/ui/DhModal.vue'
import DhPagination from '@/components/ui/DhPagination.vue'
import DhSelect from '@/components/ui/DhSelect.vue'
import DhSkeleton from '@/components/ui/DhSkeleton.vue'
import DhSparkline from '@/components/ui/DhSparkline.vue'
import DhStatusBadge from '@/components/ui/DhStatusBadge.vue'
import DhSwitch from '@/components/ui/DhSwitch.vue'
import DhTable from '@/components/ui/DhTable.vue'
import DhTabs from '@/components/ui/DhTabs.vue'
import DhTextarea from '@/components/ui/DhTextarea.vue'
import DhTooltip from '@/components/ui/DhTooltip.vue'
import { notify } from '@/stores/notify'
import type { DropdownItem } from '@/components/ui/types'

const text = ref('')
const cleared = ref('hello')
const invalidText = ref('')
const select = ref('mysql')
const readonlyText = ref('readonly value')
const textarea = ref('')
const mode = ref('')
const modeOptions = [
  { label: '请选择同步模式', value: '', disabled: true },
  { label: '全量 full', value: 'full' },
  { label: '增量 incremental', value: 'incremental' },
  { label: '实时 CDC', value: 'cdc' }
]
const switchOn = ref(true)
const switchOff = ref(false)
const tab = ref('overview')
const page = ref(1)
const modalOpen = ref(false)
const confirmOpen = ref(false)
const confirmLoading = ref(false)
const drawerOpen = ref(false)
const lastAction = ref('—')

const selectOptions = [
  { label: 'MySQL', value: 'mysql' },
  { label: 'PostgreSQL', value: 'postgres' },
  { label: 'ClickHouse', value: 'clickhouse' }
]
const tabs = [
  { key: 'overview', label: '概览' },
  { key: 'jobs', label: '同步任务', count: 3 },
  { key: 'cdc', label: '实时 CDC', count: 1 },
  { key: 'runs', label: '运行历史', count: 18 },
  { key: 'disabled', label: '不可用', disabled: true }
]
const menuItems: DropdownItem[] = [
  { key: 'copy', label: '复制 Key', icon: 'copy' },
  { key: 'run', label: '立即运行', icon: 'play' },
  { key: 'disabled', label: '禁用项', icon: 'lock', disabled: true },
  { key: 'delete', label: '删除', icon: 'trash', danger: true, separatorBefore: true }
]
const tableRows = reactive([
  { id: 'ods_user', name: '用户宽表', status: 'ok' as const, rows: '12,480' },
  { id: 'ods_order', name: '订单明细', status: 'warn' as const, rows: '48,201' },
  { id: 'ads_yield', name: '良率汇总', status: 'danger' as const, rows: '—' }
])
const sparkValues = [12, 18, 15, 22, 20, 26, 31]
const sparkLabels = ['周一', '周二', '周三', '周四', '周五', '周六', '周日']

function onMenuSelect(key: string): void {
  lastAction.value = `选择：${key}`
}

function openConfirm(): void {
  confirmLoading.value = false
  confirmOpen.value = true
}

function onConfirm(): void {
  confirmLoading.value = true
  window.setTimeout(() => {
    confirmLoading.value = false
    confirmOpen.value = false
    notify('success', '已删除（示例）')
  }, 800)
}

function pushToast(type: 'success' | 'info' | 'error'): void {
  if (type === 'error') {
    notify('error', '操作失败，请稍后重试（示例）', 'trace_01HZX9Y8K7Q6R5S4T3U2V1W0X9')
  } else if (type === 'success') {
    notify('success', '保存成功（示例）')
  } else {
    notify('info', '这是一条提示信息（示例）')
  }
}
</script>

<template>
  <div class="dh-uikit">
    <header class="dh-uikit__head">
      <h1>UI 组件示例（仅开发环境）</h1>
      <p>Phase 3 原语走查：全部状态矩阵与键盘行为（Tab / Esc / 方向键 / 焦点归还）。</p>
    </header>

    <DhCard title="按钮 DhButton" description="primary / secondary / ghost / subtle / danger / danger-solid；sm / md / lg；loading / disabled">
      <div class="dh-row dh-uikit__wrap">
        <DhButton variant="primary">主按钮</DhButton>
        <DhButton>次按钮</DhButton>
        <DhButton variant="ghost">幽灵按钮</DhButton>
        <DhButton variant="subtle">低调按钮</DhButton>
        <DhButton variant="danger">危险按钮</DhButton>
        <DhButton variant="danger-solid">危险实心</DhButton>
        <DhButton size="sm" icon="plus">小按钮</DhButton>
        <DhButton size="lg" variant="primary" icon="refresh">大按钮</DhButton>
        <DhButton variant="primary" loading>加载中</DhButton>
        <DhButton disabled>禁用</DhButton>
        <DhButton variant="primary" disabled>禁用主按钮</DhButton>
        <DhButton variant="primary" block>占满宽度</DhButton>
        <DhButton variant="ghost" @click="lastAction = '点击已透传'">点击透传</DhButton>
      </div>
      <div class="dh-row dh-uikit__wrap">
        <DhIconButton icon="search" label="搜索" />
        <DhIconButton icon="refresh" label="刷新" variant="secondary" />
        <DhIconButton icon="settings" label="设置（小）" size="sm" />
        <DhIconButton icon="trash" label="禁用图标按钮" variant="secondary" disabled />
        <DhTooltip text="Tooltip 延迟 300ms 出现">
          <DhIconButton icon="info" label="提示" />
        </DhTooltip>
        <DhCopyButton text="datahub:source:read" label="复制权限码" />
      </div>
    </DhCard>

    <DhCard title="表单控件" description="DhField / DhInput / DhSelect / DhTextarea / DhSwitch，含错误与禁用状态">
      <div class="dh-uikit__grid">
        <DhField label="普通输入" hint="获得焦点时出现焦点环" v-slot="field">
          <DhInput :id="field.id" v-model="text" icon="user" clearable placeholder="请输入关键词" :aria-describedby="field.describedBy" />
        </DhField>
        <DhField label="必填（带清除）" required v-slot="field">
          <DhInput :id="field.id" v-model="cleared" clearable :aria-describedby="field.describedBy" />
        </DhField>
        <DhField label="校验失败" error="名称需为 2–32 个字符" v-slot="field">
          <DhInput :id="field.id" v-model="invalidText" :invalid="true" :aria-describedby="field.describedBy" placeholder="触发错误态" />
        </DhField>
        <DhField label="只读" v-slot="field">
          <DhInput :id="field.id" v-model="readonlyText" readonly :aria-describedby="field.describedBy" />
        </DhField>
        <DhField label="禁用" v-slot="field">
          <DhInput :id="field.id" model-value="不可编辑" disabled :aria-describedby="field.describedBy" />
        </DhField>
        <DhField label="数据源类型" v-slot="field">
          <DhSelect :id="field.id" v-model="select" :options="selectOptions" :aria-describedby="field.describedBy" />
        </DhField>
        <DhField label="小尺寸选择" v-slot="field">
          <DhSelect :id="field.id" v-model="select" :options="selectOptions" size="sm" :aria-describedby="field.describedBy" />
        </DhField>
        <DhField label="字段映射（JSON）" hint="textarea 可纵向拉伸" v-slot="field">
          <DhTextarea :id="field.id" v-model="textarea" :rows="3" placeholder='{"src":"id","dst":"id"}' :aria-describedby="field.describedBy" />
        </DhField>
        <div class="dh-uikit__switch-row">
          <DhSwitch v-model="switchOn" aria-label="创建后启用（开）" />
          <span>开：{{ switchOn }}</span>
          <DhSwitch v-model="switchOff" aria-label="创建后启用（关）" />
          <span>关：{{ switchOff }}</span>
          <DhSwitch :model-value="true" disabled aria-label="禁用开关" />
          <span>禁用</span>
        </div>
      </div>
    </DhCard>

    <DhCard title="标签页 DhTabs" description="左右方向键 / Home / End 切换；active 下划线">
      <DhTabs v-model="tab" :tabs="tabs" aria-label="示例标签页" id-prefix="demo" />
      <p class="dh-uikit__note">当前：{{ tab }}</p>
    </DhCard>

    <DhCard title="状态徽标 DhStatusBadge" description="胶囊与色点两种形态；文字 + 色点 + 浅底，不单用颜色传意">
      <div class="dh-row dh-uikit__wrap">
        <DhStatusBadge tone="ok">正常</DhStatusBadge>
        <DhStatusBadge tone="warn">重连中</DhStatusBadge>
        <DhStatusBadge tone="danger">失败</DhStatusBadge>
        <DhStatusBadge tone="info">运行中</DhStatusBadge>
        <DhStatusBadge tone="neutral">已停用</DhStatusBadge>
        <DhStatusBadge tone="cdc">实时 CDC</DhStatusBadge>
      </div>
      <div class="dh-row dh-uikit__wrap">
        <DhStatusBadge tone="ok" dot>healthy</DhStatusBadge>
        <DhStatusBadge tone="warn" dot>reconnecting</DhStatusBadge>
        <DhStatusBadge tone="danger" dot>error</DhStatusBadge>
        <DhStatusBadge tone="neutral" dot>stopped</DhStatusBadge>
      </div>
    </DhCard>

    <DhCard title="卡片 / KPI / Sparkline" description="DhCard 槽位、DhKpiCard 趋势与进度、DhSparkline 折线与柱状">
      <div class="stat-grid">
        <DhKpiCard label="部署自检" value="16 / 16" foot="全部通过" />
        <DhKpiCard label="近 7 日产量" value="62,509" foot="较上周 +8.4%" :trend="{ text: '+8.4%', direction: 'up' }" :progress="68" />
        <DhKpiCard label="待处理告警" value="3" foot="较昨日 -2" :trend="{ text: '-2', direction: 'down' }" :progress="18" />
        <DhKpiCard label="扩展加载" value="7 / 7" foot="全部已启用" :trend="{ text: '持平', direction: 'flat' }" :progress="100" />
      </div>
      <div class="dh-uikit__sparks">
        <div>
          <p class="dh-uikit__note">折线</p>
          <DhSparkline :values="sparkValues" :labels="sparkLabels" aria-label="近 7 日产量折线" />
        </div>
        <div>
          <p class="dh-uikit__note">柱状</p>
          <DhSparkline type="bar" :values="sparkValues" :labels="sparkLabels" aria-label="近 7 日产量柱状" />
        </div>
      </div>
      <DhCard compact title="紧凑卡片" description="padding 16px 的嵌套卡片">
        <p class="dh-uikit__note">支持 header / actions / footer 槽位。</p>
        <template #actions>
          <DhButton size="sm" variant="ghost">操作</DhButton>
        </template>
      </DhCard>
    </DhCard>

    <DhCard title="表格 / 分页 / 空态 / 骨架" description="DhTable 横向滚动容器；DhPagination；DhEmpty；DhSkeleton">
      <DhTable sticky max-height="200px" label="示例数据表">
        <table class="table">
          <thead>
            <tr>
              <th scope="col">表名</th>
              <th scope="col">名称</th>
              <th scope="col">状态</th>
              <th scope="col" class="num">行数</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in tableRows" :key="row.id">
              <td><DhCode>{{ row.id }}</DhCode></td>
              <td>{{ row.name }}</td>
              <td><DhStatusBadge :tone="row.status" dot>{{ row.status }}</DhStatusBadge></td>
              <td class="num">{{ row.rows }}</td>
            </tr>
          </tbody>
        </table>
      </DhTable>
      <DhPagination :page="page" :page-size="10" :total="42" @update:page="page = $event" />
      <div class="dh-uikit__two">
        <DhEmpty title="暂无同步任务" description="创建第一个任务后，可在此查看运行状态与延迟。">
          <DhButton variant="primary" size="sm" icon="plus">创建任务</DhButton>
        </DhEmpty>
        <div class="dh-uikit__skel">
          <p class="dh-uikit__note">骨架屏（延迟 0ms 立即显示）</p>
          <DhSkeleton variant="text" :rows="3" :delay="0" />
          <DhSkeleton variant="card" :delay="0" />
          <DhSkeleton variant="table" :rows="4" :delay="0" />
        </div>
      </div>
    </DhCard>

    <DhCard title="浮层" description="DhModal / DhConfirm / DhDrawer / DhDropdown / DhToast，均支持 Esc、焦点圈定与焦点归还">
      <div class="dh-row dh-uikit__wrap">
        <DhButton @click="modalOpen = true">打开 Modal</DhButton>
        <DhButton variant="danger" @click="openConfirm">打开 Confirm（danger）</DhButton>
        <DhButton @click="drawerOpen = true">打开 Drawer</DhButton>
        <DhDropdown :items="menuItems" label="行操作" @select="onMenuSelect">
          <template #trigger="{ open }">
            <DhButton size="sm" icon-right="chevron-down" :aria-expanded="open" aria-haspopup="menu">
              更多操作
            </DhButton>
          </template>
        </DhDropdown>
        <DhButton variant="primary" @click="pushToast('success')">成功 Toast</DhButton>
        <DhButton @click="pushToast('info')">信息 Toast</DhButton>
        <DhButton variant="danger" @click="pushToast('error')">错误 Toast（带 trace）</DhButton>
        <span class="dh-uikit__note">最近：{{ lastAction }}</span>
      </div>
    </DhCard>

    <DhModal v-model="modalOpen" title="示例弹窗" size="md">
      <p>弹窗内容区域；按 Esc 或点击遮罩关闭，关闭后焦点回到触发按钮。</p>
      <template #footer>
        <DhButton @click="modalOpen = false">取消</DhButton>
        <DhButton variant="primary" @click="modalOpen = false">确定</DhButton>
      </template>
    </DhModal>

    <DhConfirm
      v-model="confirmOpen"
      title="删除同步任务"
      message="删除后任务配置与运行历史将不可恢复，确认继续？"
      confirm-text="删除"
      danger
      :loading="confirmLoading"
      @confirm="onConfirm"
    />

    <DhDrawer v-model="drawerOpen" title="新建同步任务">
      <div class="dh-stack dh-gap-4">
        <DhField label="任务 Key" required v-slot="field">
          <DhInput :id="field.id" placeholder="如 ods_user_full" :aria-describedby="field.describedBy" />
        </DhField>
        <DhField label="同步模式" v-slot="field">
          <DhSelect :id="field.id" v-model="mode" :options="modeOptions" :aria-describedby="field.describedBy" />
        </DhField>
      </div>
      <template #footer>
        <DhButton @click="drawerOpen = false">取消</DhButton>
        <DhButton variant="primary" @click="drawerOpen = false">创建任务</DhButton>
      </template>
    </DhDrawer>
  </div>
</template>

<style scoped>
.dh-uikit {
  max-width: 1180px;
  margin: 0 auto;
  padding: 32px 24px 64px;
  display: flex;
  flex-direction: column;
  gap: 20px;
  background: var(--dh-color-canvas);
}

.dh-uikit__head h1 {
  margin-bottom: 4px;
}

.dh-uikit__head p {
  margin: 0;
  color: var(--dh-color-text-muted);
  font: var(--dh-text-sm);
}

.dh-uikit__wrap {
  flex-wrap: wrap;
  gap: 10px;
  margin-top: 12px;
}

.dh-uikit__grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
  gap: 16px;
}

.dh-uikit__switch-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  color: var(--dh-color-text-secondary);
  font: var(--dh-text-sm);
}

.dh-uikit__note {
  margin: 8px 0 0;
  color: var(--dh-color-text-muted);
  font: var(--dh-text-caption);
}

.dh-uikit__sparks {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
  gap: 20px;
  margin-top: 16px;
}

.dh-uikit__two {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
  gap: 16px;
  margin-top: 16px;
}

.dh-uikit__skel {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
</style>
