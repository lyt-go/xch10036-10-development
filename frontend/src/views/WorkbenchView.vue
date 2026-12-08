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

    <div class="table-scroll"><table class="data-table">
      <thead>
        <tr>
          <th v-for="column in meta.fields" :key="column">{{ column }}</th>
          <th>当前状态</th>
          <th>可执行动作</th>
          <th>关联</th>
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
              @click="onRowAction(action, row)"
            >
              {{ action }}
            </button>
          </td>
          <td>
            <button
              class="link"
              type="button"
              :data-testid="`cross-ref-${row.id}`"
              @click="toggleRefs(row)"
            >
              {{ expandedRow === row.id ? '收起' : '查看关联' }}
            </button>
            <button
              v-if="meta.key === 'bridge_register'"
              class="link seal-check-link"
              type="button"
              :data-testid="`seal-check-${row.id}`"
              @click="toggleSealReport(row)"
            >
              {{ sealReportRow?.id === row.id ? '收起封存核对' : '封存核对' }}
            </button>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="meta.fields.length + 3" class="empty-state">
            暂无{{ meta.name }}数据，可先登记{{ meta.entity }}
          </td>
        </tr>
      </tbody>
    </table></div>

    <!-- 跨模块关联面板 -->
    <div v-if="expandedRow && crossRefs" class="cross-ref-panel" data-testid="cross-ref-panel">
      <h4>关联信息 - {{ crossRefs.entry?.status || '未知' }}</h4>
      <div v-if="crossRefs.total_outgoing === 0 && crossRefs.total_incoming === 0" class="cross-empty">
        暂无跨模块关联
      </div>
      <div v-if="crossRefs.total_outgoing > 0" class="cross-section">
        <h5>出向关联 ({{ crossRefs.total_outgoing }})</h5>
        <ul>
          <li v-for="ref in crossRefs.refs?.outgoing" :key="`out-${ref.module}-${ref.id}`" class="cross-item out">
            <span class="cross-type">{{ ref.ref_type }}</span>
            <span class="cross-module">{{ ref.module }}</span>
            <span class="cross-summary">{{ ref.summary || `#${ref.id}` }}</span>
          </li>
        </ul>
      </div>
      <div v-if="crossRefs.total_incoming > 0" class="cross-section">
        <h5>入向关联 ({{ crossRefs.total_incoming }})</h5>
        <ul>
          <li v-for="ref in crossRefs.refs?.incoming" :key="`in-${ref.module}-${ref.id}`" class="cross-item in">
            <span class="cross-type">{{ ref.ref_type }}</span>
            <span class="cross-module">{{ ref.module }}</span>
            <span class="cross-summary">{{ ref.summary || `#${ref.id}` }}</span>
          </li>
        </ul>
      </div>
    </div>

    <!-- 桥梁档案封存核对面板：签认有效性、旧签名、负责接手人 -->
    <div v-if="sealReport" class="seal-panel" data-testid="seal-report-panel">
      <div class="seal-head">
        <h4>封存待办核对 - {{ sealReport.桥梁 }}</h4>
        <span :class="sealReport.can_seal ? 'seal-badge ok' : 'seal-badge block'" data-testid="seal-readiness">
          {{ sealReport.can_seal ? '签认齐全，可封存' : '仍欠有效签字，不能封存' }}
        </span>
      </div>
      <ul v-if="sealReport.blockers.length" class="seal-blockers" data-testid="seal-blockers">
        <li v-for="(item, idx) in sealReport.blockers" :key="`block-${idx}`">{{ item }}</li>
      </ul>
      <div v-for="todo in sealReport.todos" :key="`seal-todo-${todo.task_id}`" class="seal-todo">
        <div class="seal-todo-head">
          <strong>{{ todo.任务编号 }}</strong>
          <span class="seal-meta">部位：{{ todo.检查部位 || '—' }}</span>
          <span class="seal-meta">任务状态：{{ todo.任务状态 }}</span>
          <span :class="todo.签认是否已有效 ? 'seal-badge ok' : 'seal-badge block'">
            签认{{ todo.签认状态 }}
          </span>
          <span class="seal-meta" v-if="todo.负责接手人">负责接手人：{{ todo.负责接手人 }}</span>
        </div>
        <div v-for="part in todo.部位核对" :key="`part-${part.部位}`" class="seal-part" :data-part="part.部位">
          <div class="seal-part-line">
            <span class="part-name">{{ part.部位 }}</span>
            <span :class="part.签认有效 ? 'seal-badge ok' : 'seal-badge block'">
              {{ part.签认有效 ? '有效签认' : '欠有效签字' }}
            </span>
            <span class="seal-meta" v-if="part.签收人">当时签收人：{{ part.签收人 }}（{{ part.签收身份 || '—' }}）</span>
            <span class="seal-meta" v-if="part.签认时间">签收时间：{{ part.签认时间 }}</span>
            <span class="seal-meta" v-if="part.交接编号">交接凭据：{{ part.交接编号 }}</span>
          </div>
          <p class="seal-reason">{{ part.有效性说明 }}</p>
          <p v-if="part.接手依据" class="seal-handover">接手依据：{{ part.接手依据 }}</p>
          <details v-if="part.已受理旧签名" class="old-signature">
            <summary>核对已受理的旧签名（{{ (part.已受理旧签名 as Record<string, unknown>)['签认编号'] }}）</summary>
            <pre>{{ JSON.stringify(part.已受理旧签名, null, 2) }}</pre>
          </details>
        </div>
      </div>
      <p class="seal-generated">核对时点：{{ sealReport.generated_at || '当前' }}</p>
    </div>

    <!-- 巡检完工签认对话框：签收人/时间/部位/交接凭据/幂等键 -->
    <div v-if="signDialog" class="modal-backdrop" data-testid="sign-modal">
      <form class="modal" @submit.prevent="submitSign">
        <h3>完工签认 - {{ signDialog.row['任务编号'] }}</h3>
        <p class="modal-hint">
          固定指派技师可直接签认；代班技师须持有覆盖该部位且在接班时间内的有效交接凭据。
          断线重试请复用同一幂等键，系统返回同一次完工采信结果。
        </p>
        <label class="create-field">
          <span>签收技师</span>
          <input v-model="signDialog.signer" data-testid="sign-signer" required />
        </label>
        <label class="create-field">
          <span>签认时间</span>
          <input v-model="signDialog.signedAt" type="datetime-local" data-testid="sign-time" required />
        </label>
        <label class="create-field">
          <span>签认部位</span>
          <input v-model="signDialog.parts" data-testid="sign-parts" required />
        </label>
        <label class="create-field">
          <span>代班交接编号（固定指派技师可留空）</span>
          <input v-model="signDialog.handoverNo" data-testid="sign-handover" placeholder="如 DH-2026-1201" />
        </label>
        <label class="create-field">
          <span>幂等键（重试时保持不变）</span>
          <input v-model="signDialog.idemKey" data-testid="sign-idem" required />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="signDialog = null">取消</button>
          <button class="btn primary" data-testid="sign-submit" type="submit" :disabled="signDialog.submitting">
            {{ signDialog.submitting ? '提交中…' : '提交完工签认' }}
          </button>
        </div>
      </form>
    </div>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>登记{{ meta.entity }}</h3>
        <label v-for="field in meta.fields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input v-model="createValues[field]" :data-testid="`create-${field}`" :required="meta.fields.slice(0, 3).includes(field)" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
      <span v-if="noticeMessage" class="notice-text" data-testid="notice-message">{{ noticeMessage }}</span>
      <span v-if="errorMessage" class="error-text" data-testid="error-message">{{ errorMessage }}</span>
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
  fetchCrossRefs,
  fetchSealTodo,
} from '@/api/backend-service'
import type { EntryRow, SealTodoReport } from '@/data/types'

const props = defineProps<{ moduleKey: string }>()
const meta = moduleMeta(props.moduleKey)
const rows = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const noticeMessage = ref('')
const filters = ref<Record<string, string>>({})
const filterFields = meta.fields.slice(0, 3)
const showCreate = ref(false)
const creating = ref(false)
const createValues = ref<Record<string, string>>({})

const expandedRow = ref<number | null>(null)
const crossRefs = ref<{
  entry: Record<string, unknown>
  refs: { outgoing: Array<{ module: string; id: number; ref_type: string; summary: string | null }>; incoming: Array<{ module: string; id: number; ref_type: string; summary: string | null }> }
  total_outgoing: number
  total_incoming: number
} | null>(null)

const sealReport = ref<SealTodoReport | null>(null)
const sealReportRow = ref<EntryRow | null>(null)

type SignDialogState = {
  row: EntryRow
  signer: string
  signedAt: string
  parts: string
  handoverNo: string
  idemKey: string
  submitting: boolean
}
const signDialog = ref<SignDialogState | null>(null)

function nowLocalInput(): string {
  const d = new Date()
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`
}

function openSignDialog(row: EntryRow) {
  errorMessage.value = ''
  noticeMessage.value = ''
  signDialog.value = {
    row,
    signer: String(row['指派技师'] ?? ''),
    signedAt: nowLocalInput(),
    parts: String(row['检查部位'] ?? ''),
    handoverNo: '',
    idemKey: `SIGN-${row.id}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`,
    submitting: false,
  }
}

async function submitSign() {
  const dialog = signDialog.value
  if (!dialog) return
  dialog.submitting = true
  errorMessage.value = ''
  try {
    const result = await applyAction(meta.key, Number(dialog.row.id), '完成任务', {
      signer: dialog.signer.trim(),
      signed_at: dialog.signedAt.replace('T', ' '),
      parts: dialog.parts.trim(),
      ...(dialog.handoverNo.trim() ? { delegation_ref: dialog.handoverNo.trim() } : {}),
      idempotency_key: dialog.idemKey.trim(),
    })
    if (!result.ok) throw new Error(result.message)
    noticeMessage.value = result.message
    signDialog.value = null
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '完工签认提交失败'
  } finally {
    if (signDialog.value) signDialog.value.submitting = false
  }
}

async function toggleSealReport(row: EntryRow) {
  if (sealReportRow.value?.id === row.id && sealReport.value) {
    sealReport.value = null
    sealReportRow.value = null
    return
  }
  sealReportRow.value = row
  sealReport.value = null
  errorMessage.value = ''
  try {
    sealReport.value = await fetchSealTodo(String(row['桥梁名称'] ?? ''))
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '封存待办读取失败'
  }
}

async function toggleRefs(row: EntryRow) {
  if (expandedRow.value === row.id) {
    expandedRow.value = null
    crossRefs.value = null
    return
  }
  expandedRow.value = Number(row.id)
  crossRefs.value = null
  try {
    crossRefs.value = await fetchCrossRefs(meta.key, Number(row.id))
  } catch (e) {
    errorMessage.value = e instanceof Error ? e.message : '关联信息加载失败'
  }
}

const stats = computed(() => [
  { label: meta.metrics[0], value: total.value },
  { label: meta.metrics[1], value: rows.value.filter((row) => row.status === meta.statuses[1]).length },
  {
    label: meta.metrics[2],
    value: rows.value.filter((row) => row.status === (meta.statuses.includes('已确认') ? '已确认' : meta.statuses[meta.statuses.length - 1])).length,
  },
])
const statusSummary = computed(() =>
  meta.statuses.map((status) => ({
    status,
    count: rows.value.filter((row) => String(row.status) === status).length,
  })),
)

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

async function onRowAction(action: string, row: EntryRow) {
  // 巡检完工必须携带签收人与幂等上下文，弹出签认对话框完成授权核验
  if (meta.key === 'inspection_task' && action === '完成任务') {
    openSignDialog(row)
    return
  }
  await runAction(action, row)
}

async function runAction(action: string, row: EntryRow) {
  errorMessage.value = ''
  noticeMessage.value = ''
  try {
    const result = await applyAction(meta.key, Number(row.id), action)
    if (!result.ok) throw new Error(result.message)
    noticeMessage.value = result.message
    if (meta.key === 'bridge_register' && action === '封存档案' && sealReportRow.value?.id === row.id) {
      sealReport.value = null
      sealReportRow.value = null
    }
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  }
}

let requestNumber = 0
async function reload() {
  const current = ++requestNumber
  errorMessage.value = ''
  try {
    const payload = await listEntries(meta.key, filters.value)
    if (current !== requestNumber) return
    rows.value = payload.items
    total.value = payload.total
  } catch (error) {
    if (current === requestNumber) errorMessage.value = error instanceof Error ? error.message : '业务列表读取失败'
  }
}

onMounted(reload)
</script>

<style scoped>
.cross-ref-panel {
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  padding: 16px;
  margin: 16px 0;
}
.cross-ref-panel h4 {
  margin: 0 0 12px;
  font-size: 15px;
  color: #1e293b;
}
.cross-ref-panel h5 {
  margin: 8px 0 4px;
  font-size: 13px;
  color: #64748b;
}
.cross-empty {
  color: #94a3b8;
  font-size: 13px;
  padding: 8px 0;
}
.cross-section ul {
  list-style: none;
  padding: 0;
  margin: 0;
}
.cross-item {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 4px 8px;
  font-size: 13px;
  border-radius: 4px;
}
.cross-item.out {
  background: #eff6ff;
  color: #1d4ed8;
}
.cross-item.in {
  background: #f0fdf4;
  color: #15803d;
}
.cross-type {
  font-size: 11px;
  padding: 1px 6px;
  background: rgba(0,0,0,0.06);
  border-radius: 3px;
  white-space: nowrap;
}
.cross-module {
  font-weight: 600;
  white-space: nowrap;
}
.cross-summary {
  color: #475569;
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.seal-check-link {
  margin-left: 10px;
  color: #b45309;
}
.seal-panel {
  background: #fffbeb;
  border: 1px solid #fcd34d;
  border-radius: 8px;
  padding: 16px;
  margin: 16px 0;
}
.seal-head {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}
.seal-head h4 {
  margin: 0;
  font-size: 15px;
  color: #78350f;
}
.seal-badge {
  display: inline-block;
  font-size: 12px;
  padding: 2px 10px;
  border-radius: 999px;
  white-space: nowrap;
  font-weight: 600;
}
.seal-badge.ok {
  background: #dcfce7;
  color: #15803d;
}
.seal-badge.block {
  background: #fee2e2;
  color: #b91c1c;
}
.seal-blockers {
  margin: 10px 0 0;
  padding-left: 20px;
  color: #b91c1c;
  font-size: 13px;
  line-height: 1.7;
}
.seal-todo {
  margin-top: 14px;
  padding: 10px 12px;
  background: #ffffff;
  border: 1px solid #fde68a;
  border-radius: 6px;
}
.seal-todo-head {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  font-size: 13px;
  color: #1e293b;
}
.seal-meta {
  color: #64748b;
  font-size: 12px;
}
.seal-part {
  margin-top: 8px;
  padding: 8px 10px;
  border-top: 1px dashed #fde68a;
}
.seal-part-line {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  font-size: 13px;
}
.part-name {
  font-weight: 700;
  color: #78350f;
}
.seal-reason {
  margin: 6px 0 2px;
  font-size: 12px;
  color: #92400e;
  line-height: 1.6;
}
.seal-handover {
  margin: 2px 0;
  font-size: 12px;
  color: #1d4ed8;
}
.old-signature summary {
  cursor: pointer;
  font-size: 12px;
  color: #475569;
}
.old-signature pre {
  margin: 8px 0 0;
  padding: 10px;
  background: #f8fafc;
  border-radius: 6px;
  font-size: 12px;
  overflow-x: auto;
}
.seal-generated {
  margin: 10px 0 0;
  font-size: 12px;
  color: #94a3b8;
}
.notice-text {
  color: #15803d;
  font-size: 13px;
}
.modal-hint {
  margin: 0 0 12px;
  font-size: 12px;
  color: #64748b;
  line-height: 1.6;
}
</style>