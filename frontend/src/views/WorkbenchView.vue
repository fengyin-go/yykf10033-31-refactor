<template>
  <section class="page" :data-module="meta.key">
    <header class="page-head">
      <div>
        <h2>{{ meta.name }}</h2>
        <p class="page-desc">{{ meta.desc }}</p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="open-create" type="button" @click="openCreate">
          登记{{ meta.entity }}
        </button>
        <button class="btn" data-testid="export" type="button" @click="exportRows">
          导出{{ meta.name }}清单
        </button>
      </div>
    </header>

    <div class="stat-row">
      <article v-for="item in stats" :key="item.label" class="stat-card">
        <span class="stat-label">{{ item.label }}</span>
        <strong class="stat-value">{{ item.value }}</strong>
      </article>
    </div>

    <p class="status-legend">
      <span v-for="item in statusSummary" :key="item.status" class="legend-item">
        {{ item.status }}：{{ item.count }}
      </span>
    </p>

    <form class="filter-bar" @submit.prevent="reload">
      <label v-for="field in filterFields" :key="field" class="filter-item">
        <span>{{ field }}</span>
        <input v-model="filters[field]" :data-testid="`filter-${field}`" :placeholder="`按${field}检索`" />
      </label>
      <button class="btn" data-testid="query" type="submit">查询</button>
      <button class="btn ghost" data-testid="reset" type="button" @click="resetFilters">重置条件</button>
    </form>

    <table class="data-table">
      <thead>
        <tr>
          <th v-for="column in meta.fields" :key="column">{{ column }}</th>
          <th>当前状态</th>
          <th>可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="String(row.id)" :data-testid="`row-${row.id}`" :data-status="String(row.status)">
          <td v-for="column in meta.fields" :key="column">{{ row[column] ?? '—' }}</td>
          <td>{{ row.status }}</td>
          <td class="row-actions">
            <button
              v-for="action in meta.actions"
              :key="action"
              class="link"
              type="button"
              :data-testid="`action-${row.id}-${action}`"
              @click="runAction(action, row)"
            >
              {{ action }}
            </button>
            <button
              v-if="isHandoverModule"
              class="link"
              type="button"
              :data-testid="`handover-${row.id}`"
              @click="refreshHandover(row)"
            >
              交接详情
            </button>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="meta.fields.length + 2" class="empty-state">
            暂无{{ meta.name }}数据，可先登记{{ meta.entity }}
          </td>
        </tr>
      </tbody>
    </table>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>登记{{ meta.entity }}</h3>
        <label v-for="field in meta.fields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input v-model="createValues[field]" :data-testid="`create-${field}`" required />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <!-- 跨模块联动展示 -->
    <section v-if="crossFlowData.tips.length" class="cross-module-section">
      <h3>跨模块联动</h3>
      <div class="cross-module-hint">
        <p v-for="tip in crossFlowData.tips" :key="tip.id" class="flow-tip">
          <span class="flow-arrow">{{ crossFlowData.fromLabel }}</span>
          <span class="flow-label">{{ tip.label }}</span>
          <span class="flow-count">已触发{{ tip.count }}条关联数据</span>
        </p>
      </div>
      <div class="cross-module-grid">
        <article
          v-for="target in crossFlowData.targets"
          :key="target.key"
          class="cross-card"
          :class="{ active: target.count > 0 }"
        >
          <span class="cross-name">{{ target.name }}</span>
          <strong class="cross-value">{{ target.count }}条</strong>
          <small class="cross-desc">{{ target.desc }}</small>
        </article>
      </div>
    </section>

    <!-- 受理 → 风评交接：谁接续、从哪个编号继续、已确认填写 -->
    <section v-if="isHandoverModule" class="handover-section" data-testid="handover-panel">
      <h3>受理 → 风评交接</h3>
      <p v-if="handoverHint" class="handover-hint" data-testid="handover-hint">{{ handoverHint }}</p>
      <p v-else class="handover-hint">受理一笔申请后，这里显示接续人和继续填写的风评编号。</p>
      <p v-if="handover && !handover.can_handover" class="handover-warn" data-testid="handover-warn">
        交接尚未完成，不能凭该申请提交复核。
      </p>
      <p v-if="recovery && recovery.verified === false" class="handover-warn" data-testid="handover-unverified">
        受理请求号与交接凭据不一致，请核对后重试。
      </p>
      <div v-if="recovery" class="handover-grid" data-testid="handover-recovery">
        <div>
          <span class="handover-label">接续人</span>
          <strong data-testid="handover-owner">{{ recovery.handover?.受理人 ?? '—' }}</strong>
        </div>        <div>
          <span class="handover-label">受理请求号</span>
          <strong data-testid="handover-request">{{ recovery.handover?.受理请求号 ?? '—' }}</strong>
        </div>
        <div>
          <span class="handover-label">继续填写的风评编号</span>
          <strong data-testid="handover-risk-no">{{ recovery.next_risk_no || '—' }}</strong>
        </div>
        <div>
          <span class="handover-label">已确认填写</span>
          <strong data-testid="handover-confirmed">{{ confirmedText }}</strong>
        </div>
        <div>
          <span class="handover-label">风评待办</span>
          <strong data-testid="handover-work-items">
            {{ (recovery.work_items ?? []).map((item) => `${item.风评编号}：${item.状态}${item.可复核 ? '（可复核）' : ''}`).join('；') || '—' }}
          </strong>
        </div>
      </div>
      <form v-if="props.moduleKey === 'risk_assess' && recovery?.can_handover" class="handover-draft" @submit.prevent="saveDraft">
        <label v-for="field in draftFields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input v-model="draftValues[field]" :data-testid="`draft-${field}`" />
        </label>
        <button class="btn primary" type="submit" data-testid="save-draft" :disabled="savingDraft">
          {{ savingDraft ? '保存中…' : '保存风评草稿' }}
        </button>
      </form>
    </section>

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  createEntry,
  downloadEntries,
  listEntries,
  moduleMeta,
  runAction as applyAction,
  loadHandover,
  saveRiskDraft,
} from '@/api/backend-service'
import type { EntryRow, HandoverSnapshot } from '@/data/types'

// 跨模块联动关系映射
const CROSS_FLOW_MAP: Record<string, { label: string; targets: Array<{ key: string; name: string; desc: string }> }> = {
  application: {
    label: '受理申请后自动创建风评草稿',
    targets: [{ key: 'risk_assess', name: '风险评估', desc: '受理后自动生成风险评估草稿' }],
  },
  risk_assess: {
    label: '复核通过后自动创建审批流程',
    targets: [{ key: 'approval', name: '审批流程', desc: '风评通过后创建审批流程' }],
  },
  approval: {
    label: '审批通过后触发合同和抵押物关联',
    targets: [
      { key: 'contract', name: '合同签订', desc: '审批通过后自动创建合同' },
      { key: 'collateral', name: '抵押物管理', desc: '审批通过后关联抵押物' },
    ],
  },
  contract: {
    label: '合同生效后生成还款计划',
    targets: [{ key: 'repayment', name: '还款记录', desc: '合同生效后生成12期还款计划' }],
  },
  repayment: {
    label: '逾期后触发催收管理',
    targets: [{ key: 'collection', name: '催收管理', desc: '还款逾期自动创建催收单' }],
  },
  review_report: {
    label: '审核通过后联动报表逾期率',
    targets: [{ key: 'report', name: '报表统计', desc: '贷后检查联动逾期率更新' }],
  },
}

const props = defineProps<{ moduleKey: string }>()
const meta = moduleMeta(props.moduleKey)
const rows = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const filters = ref<Record<string, string>>({})
const filterFields = meta.fields.slice(0, 3)
const showCreate = ref(false)
const creating = ref(false)
const createValues = ref<Record<string, string>>({})
const stats = computed(() => [
  { label: meta.metrics[0], value: total.value },
  { label: meta.metrics[1], value: rows.value.filter((row) => row.status === meta.statuses[1]).length },
  {
    label: meta.metrics[2],
    value: rows.value.filter((row) => row.status === meta.statuses[meta.statuses.length - 1]).length,
  },
])
const statusSummary = computed(() =>
  meta.statuses.map((status) => ({
    status,
    count: rows.value.filter((row) => String(row.status) === status).length,
  })),
)

// 受理 → 风评交接：两个页面共用同一份恢复视图
const isHandoverModule = computed(() => ['application', 'risk_assess'].includes(props.moduleKey))
const handover = ref<HandoverSnapshot | null>(null)
const recovery = ref<HandoverSnapshot | null>(null)
const handoverHint = computed(() => recovery.value?.resume_hint || handover.value?.resume_hint || '')
const draftFields = ['信用评分', '收入负债比', '抵押物估值', '评估结论']
const draftValues = ref<Record<string, string>>({})
const savingDraft = ref(false)
const confirmedText = computed(() => {
  const entries = Object.entries(recovery.value?.confirmed ?? {})
  return entries.length ? entries.map(([field, value]) => `${field}：${value}`).join('；') : '—'
})

// 跨模块联动数据
const crossFlowData = computed(() => {
  const flow = CROSS_FLOW_MAP[props.moduleKey]
  if (!flow) return { tips: [], targets: [], fromLabel: '' }
  const fromLabel = `${meta.name} → ${flow.label}`
  return {
    fromLabel,
    tips: [
      {
        id: 1,
        label: flow.label,
        count: rows.value.filter((row) => {
          const triggers: Record<string, string> = {
            application: '受理中',
            risk_assess: '已复核',
            approval: '已通过',
            contract: '已生效',
            repayment: '逾期中',
            review_report: '已审核',
          }
          return row.status === (triggers[props.moduleKey] || '')
        }).length,
      },
    ],
    targets: flow.targets.map((t) => ({
      ...t,
      count: 0, // 实际数量需通过API查询
    })),
  }
})

function resetFilters() {
  filters.value = {}
  void reload()
}

async function exportRows() {
  errorMessage.value = ''
  try {
    await downloadEntries(meta.key, filters.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导出失败'
  }
}

function openCreate() {
  createValues.value = Object.fromEntries(meta.fields.map((field) => [field, '']))
  errorMessage.value = ''
  showCreate.value = true
}

async function submitCreate() {
  creating.value = true
  errorMessage.value = ''
  try {
    const result = await createEntry(meta.key, createValues.value)
    if (!result.ok) throw new Error(result.message)
    showCreate.value = false
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '登记失败'
  } finally {
    creating.value = false
  }
}

function newRequestId(): string {
  return `WEB-${Date.now()}-${Math.random().toString(16).slice(2, 8)}`
}

async function runAction(action: string, row: EntryRow) {
  errorMessage.value = ''
  // 同一笔受理重试时复用上一次的请求号，后端据此只落一份风评。
  // 风评页的复核等动作不新发受理请求号，避免把凭据核对结果弄脏。
  const requestId = props.moduleKey === 'application'
    ? pendingRequestIds.get(row.id) ?? newRequestId()
    : undefined
  try {
    if (requestId) {
      pendingRequestIds.set(row.id, requestId)
      rememberResume(row, requestId)
    }
    const result = await applyAction(meta.key, Number(row.id), action, requestId)
    if (!result.ok) throw new Error(result.message)
    pendingRequestIds.delete(row.id)
    await reload()
    if (isHandoverModule.value) await refreshHandover(row, requestId)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
    if (isHandoverModule.value) await refreshHandover(row, requestId)
  }
}

const pendingRequestIds = new Map<number, string>()
const resumeStoreKey = computed(() => `handover:${props.moduleKey}`)

function rememberResume(row: EntryRow, requestId: string) {
  // 中断后刷新页面也能从同一笔业务恢复。
  localStorage.setItem(resumeStoreKey.value, JSON.stringify({ id: Number(row.id), requestId }))
}

async function refreshHandover(row: EntryRow, requestId?: string) {
  if (!isHandoverModule.value) return
  const token = requestId ?? pendingRequestIds.get(row.id)
  try {
    const snapshot = await loadHandover(
      props.moduleKey === 'application' ? 'application' : 'risk_assess',
      Number(row.id),
      token,
    )
    handover.value = snapshot
    recovery.value = snapshot
    // 风评页按回执里的原受理请求号记录恢复点，刷新后仍能核对凭据。
    const savedRequest = token ?? snapshot.handover?.受理请求号
    if (savedRequest) rememberResume(row, savedRequest)
    draftValues.value = Object.fromEntries(
      draftFields.map((field) => [field, String(snapshot.risk?.[field] ?? '')]),
    )
  } catch {
    handover.value = null
    recovery.value = null
  }
}

async function saveDraft() {
  if (!recovery.value?.risk) return
  savingDraft.value = true
  errorMessage.value = ''
  try {
    const result = await saveRiskDraft(Number(recovery.value.risk.id), draftValues.value)
    if (!result.ok) throw new Error(result.message)
    draftValues.value = {}
    const row = rows.value.find((item) => Number(item.id) === Number(recovery.value?.risk?.id))
    if (row) await refreshHandover(row)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '草稿保存失败'
  } finally {
    savingDraft.value = false
  }
}

async function restoreResume() {
  // 页面重新打开时，按上次的申请/风评编号和受理请求号恢复交接视图。
  if (!isHandoverModule.value) return
  const raw = localStorage.getItem(resumeStoreKey.value)
  if (!raw) return
  try {
    const saved = JSON.parse(raw) as { id: number; requestId?: string }
    let row = rows.value.find((item) => Number(item.id) === Number(saved.id))
    if (!row && props.moduleKey === 'risk_assess' && saved.requestId) {
      // 风评页恢复时，行 id 就是风评编号；列表里找不到也按原编号取回。
      row = { id: saved.id, status: '', pending: false, abnormal: false }
    }
    if (!row) return
    await refreshHandover(row, saved.requestId)
  } catch {
    /* 恢复信息损坏时忽略，页面照常可用 */
  }
}

async function reload() {
  errorMessage.value = ''
  try {
    const payload = await listEntries(meta.key, filters.value)
    rows.value = payload.items
    total.value = payload.total
    void restoreResume()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '业务列表读取失败'
  }
}

onMounted(reload)
</script>
