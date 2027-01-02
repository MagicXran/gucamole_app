<template>
  <section class="nodes-panel" data-testid="admin-execution-nodes-panel">
    <header class="nodes-panel__head">
      <div>
        <h2>异构执行节点池（Windows RDS / Linux 容器）</h2>
        <p>统一纳管所有自研 App 执行节点；五级选机调度器按 OS/架构、就绪状态、并发余量、商业负载惩罚与本地温缓存择优分配。</p>
      </div>
      <div class="nodes-panel__actions">
        <button type="button" class="ui-btn" @click="showCreate = !showCreate">
          {{ showCreate ? '收起新增表单' : '+ 新增执行节点' }}
        </button>
        <button type="button" class="ui-btn" @click="loadNodes">刷新</button>
      </div>
    </header>

    <form v-if="showCreate" class="node-create-form" data-testid="exec-node-create-form" @submit.prevent="handleCreate">
      <div class="node-form-grid">
        <label class="field">
          <span>节点标识 *</span>
          <input v-model.trim="draft.node_key" type="text" required placeholder="win-rds-03 或 linux-sim-02">
        </label>
        <label class="field">
          <span>展示名称 *</span>
          <input v-model.trim="draft.display_name" type="text" required placeholder="Windows RDS #3 (10.0.9.109)">
        </label>
        <label class="field">
          <span>操作系统 *</span>
          <select v-model="draft.os_type" @change="syncProtocolDefaults">
            <option value="windows">Windows Server (win_exe)</option>
            <option value="linux">Linux (linux_bin)</option>
          </select>
        </label>
        <label class="field">
          <span>主机地址 / 端口 *</span>
          <div class="inline-pair">
            <input v-model.trim="draft.host" type="text" required placeholder="10.0.9.109">
            <input v-model.number="draft.port" type="number" min="0" max="65535">
          </div>
        </label>
        <label class="field">
          <span>并发上限 / 调度权重</span>
          <div class="inline-pair">
            <input v-model.number="draft.max_concurrent_sessions" type="number" min="1" max="128">
            <input v-model.number="draft.weight" type="number" min="1" max="1000">
          </div>
        </label>
        <label class="field">
          <span>能力标签（逗号分隔）</span>
          <input v-model.trim="draftCapsText" type="text" placeholder="win_exe,gpu">
        </label>
      </div>
      <div class="node-create-form__foot">
        <label class="checkbox-inline">
          <input v-model="draft.runner_ready" type="checkbox">
          <span>执行宿主已就绪（runner_ready）</span>
        </label>
        <button type="submit" class="ui-btn ui-btn--primary" :disabled="saving">保存节点</button>
      </div>
    </form>

    <div v-if="errorMessage" class="nodes-alert">{{ errorMessage }}</div>

    <table class="nodes-table">
      <thead>
        <tr>
          <th>节点 / 备注</th>
          <th>OS / 端点</th>
          <th>健康状态</th>
          <th>在线占用 / 上限</th>
          <th>宿主就绪</th>
          <th>调度状态 / 权重</th>
          <th>操作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-if="nodes.length === 0">
          <td colspan="7">暂未登记执行节点</td>
        </tr>
        <tr v-for="node in nodes" :key="node.id" :data-testid="`exec-node-row-${node.node_key}`">
          <td>
            <strong>{{ node.display_name }}</strong>
            <small class="mono">{{ node.node_key }} · {{ node.capabilities.join(', ') || '-' }}</small>
            <small v-if="node.notes" class="node-note">{{ node.notes }}</small>
          </td>
          <td>
            <UiStatusBadge :label="`${node.os_type.toUpperCase()} / ${node.arch}`" :tone="node.os_type === 'windows' ? 'info' : 'neutral'" />
            <small class="mono">{{ node.host }}:{{ node.port }} ({{ node.protocol }})</small>
          </td>
          <td>
            <UiStatusBadge
              :label="healthLabel(node.last_health_status)"
              :tone="node.last_health_status === 'healthy' ? 'success' : node.last_health_status === 'unreachable' ? 'danger' : 'neutral'"
            />
            <small v-if="node.last_health_message" class="node-note">{{ node.last_health_message }}</small>
          </td>
          <td class="ui-tabular">
            <div>自研 {{ node.active_userapp_sessions }} / {{ node.max_concurrent_sessions }}</div>
            <small v-if="node.commercial_active_sessions > 0" class="node-note">商业软件在线: {{ node.commercial_active_sessions }}</small>
          </td>
          <td class="ready-cell">
            <button
              type="button"
              class="ui-btn"
              :class="{ 'ui-btn--primary': node.runner_ready }"
              :data-testid="`toggle-ready-${node.node_key}`"
              @click="toggleReady(node)"
            >
              {{ node.runner_ready ? '已就绪' : '未就绪' }}
            </button>
          </td>
          <td>
            <div class="inline-pair">
              <select
                :value="node.status"
                :data-testid="`status-select-${node.node_key}`"
                @change="changeStatus(node, ($event.target as HTMLSelectElement).value as ExecutionNodeRecord['status'])"
              >
                <option value="active">正常调度</option>
                <option value="draining">维护排空</option>
                <option value="offline">离线停用</option>
              </select>
              <span class="weight-pill ui-tabular">权重 {{ node.weight }}</span>
            </div>
          </td>
          <td class="node-actions">
            <button
              type="button"
              class="ui-btn"
              :data-testid="`probe-node-${node.node_key}`"
              @click="handleProbe(node)"
            >
              探测健康
            </button>
            <button type="button" class="ui-btn" @click="editCapacity(node)">调配额</button>
          </td>
        </tr>
      </tbody>
    </table>
  </section>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'

import UiStatusBadge from '@/components/ui/UiStatusBadge.vue'
import { pushToast } from '@/composables/useToast'
import {
  createExecutionNode,
  listExecutionNodes,
  probeExecutionNode,
  updateExecutionNode,
} from '@/modules/apps/services/api/userApps'
import type { ExecutionNodeRecord } from '@/modules/apps/types'

const nodes = ref<ExecutionNodeRecord[]>([])
const errorMessage = ref('')
const showCreate = ref(false)
const saving = ref(false)
const draftCapsText = ref('win_exe')

const draft = reactive({
  node_key: '',
  display_name: '',
  os_type: 'windows' as 'windows' | 'linux',
  arch: 'x64' as 'x64' | 'arm64',
  host: '',
  port: 3389,
  protocol: 'rdp' as 'rdp' | 'docker_local' | 'docker_remote',
  runner_ready: false,
  max_concurrent_sessions: 8,
  weight: 100,
  status: 'active' as 'active' | 'draining' | 'offline',
  notes: '',
})

function syncProtocolDefaults() {
  if (draft.os_type === 'linux') {
    draft.protocol = 'docker_local'
    draft.port = 0
    draft.max_concurrent_sessions = 2
    draftCapsText.value = 'linux_bin,gui_vnc,tui_ssh,headless_batch'
  } else {
    draft.protocol = 'rdp'
    draft.port = 3389
    draft.max_concurrent_sessions = 8
    draftCapsText.value = 'win_exe'
  }
}

function healthLabel(status: string) {
  if (status === 'healthy') return '健康'
  if (status === 'unreachable') return '不可达'
  return '未探测'
}

async function loadNodes() {
  errorMessage.value = ''
  try {
    const res = await listExecutionNodes()
    nodes.value = res.data.items || []
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '加载执行节点列表失败'
  }
}

async function handleCreate() {
  saving.value = true
  try {
    await createExecutionNode({
      ...draft,
      capabilities: draftCapsText.value
        .split(',')
        .map((s) => s.trim())
        .filter(Boolean),
    })
    pushToast({ title: `已新增执行节点 ${draft.node_key}`, tone: 'success' })
    showCreate.value = false
    draft.node_key = ''
    draft.display_name = ''
    draft.host = ''
    await loadNodes()
  } catch (error) {
    pushToast({ title: '新增节点失败', detail: error instanceof Error ? error.message : '请检查表单参数', tone: 'danger' })
  } finally {
    saving.value = false
  }
}

async function toggleReady(node: ExecutionNodeRecord) {
  try {
    await updateExecutionNode(node.id, { runner_ready: !node.runner_ready })
    pushToast({
      title: `${node.node_key} 已切换为${!node.runner_ready ? '就绪参与调度' : '未就绪（停止新派单）'}`,
      tone: 'success',
    })
    await loadNodes()
  } catch (error) {
    pushToast({ title: '切换失败', detail: error instanceof Error ? error.message : '请重试', tone: 'danger' })
  }
}

async function changeStatus(node: ExecutionNodeRecord, status: ExecutionNodeRecord['status']) {
  try {
    await updateExecutionNode(node.id, { status })
    pushToast({ title: `${node.node_key} 状态已更新为 ${status}`, tone: 'info' })
    await loadNodes()
  } catch (error) {
    pushToast({ title: '更新状态失败', detail: error instanceof Error ? error.message : '请重试', tone: 'danger' })
  }
}

async function handleProbe(node: ExecutionNodeRecord) {
  try {
    const res = await probeExecutionNode(node.id)
    const probed = res.data.node
    pushToast({
      title: `${probed.node_key} 探测完成：${healthLabel(probed.last_health_status)}`,
      detail: probed.last_health_message || '',
      tone: probed.last_health_status === 'healthy' ? 'success' : 'warning',
    })
    await loadNodes()
  } catch (error) {
    pushToast({ title: '健康探测失败', detail: error instanceof Error ? error.message : '请重试', tone: 'danger' })
  }
}

async function editCapacity(node: ExecutionNodeRecord) {
  const rawMax = window.prompt(`设置 ${node.node_key} 最大并发会话上限（1-128）：`, String(node.max_concurrent_sessions))
  if (!rawMax) return
  const rawWeight = window.prompt(`设置 ${node.node_key} 调度权重（1-1000，越大越优先）：`, String(node.weight))
  if (!rawWeight) return
  const maxConc = Number(rawMax)
  const weight = Number(rawWeight)
  if (!Number.isFinite(maxConc) || !Number.isFinite(weight)) return
  try {
    await updateExecutionNode(node.id, { max_concurrent_sessions: Math.round(maxConc), weight: Math.round(weight) })
    pushToast({ title: `已更新 ${node.node_key} 配额与权重`, tone: 'success' })
    await loadNodes()
  } catch (error) {
    pushToast({ title: '更新配额失败', detail: error instanceof Error ? error.message : '请重试', tone: 'danger' })
  }
}

onMounted(() => {
  void loadNodes()
})
</script>

<style scoped>
.nodes-panel {
  display: grid;
  gap: 14px;
}

.nodes-panel__head {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
}

.nodes-panel__head h2 {
  margin: 0;
  font-size: 17px;
}

.nodes-panel__head p {
  margin: 4px 0 0;
  font-size: 13px;
  color: var(--portal-muted);
}

.nodes-panel__actions {
  display: flex;
  gap: 8px;
}

.node-create-form {
  display: grid;
  gap: 12px;
  padding: 14px;
  border: 1px solid var(--portal-border);
  border-radius: var(--portal-radius-md);
  background: var(--portal-surface-subtle);
}

.node-form-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
}

@media (max-width: 900px) {
  .node-form-grid {
    grid-template-columns: 1fr;
  }
}

.field {
  display: grid;
  gap: 4px;
  font-size: 12px;
  color: var(--portal-body);
}

.field input,
.field select,
.nodes-table select {
  padding: 6px 8px;
  border: 1px solid var(--portal-border-strong);
  border-radius: var(--portal-radius-sm);
  background: var(--portal-surface);
  color: var(--portal-ink);
  font: inherit;
}

.inline-pair {
  display: flex;
  align-items: center;
  gap: 6px;
}

.node-create-form__foot {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.checkbox-inline {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12.5px;
}

.nodes-alert {
  padding: 10px 12px;
  border: 1px solid var(--portal-danger-border);
  border-radius: var(--portal-radius-sm);
  background: var(--portal-danger-surface);
  color: var(--portal-danger);
  font-size: 13px;
}

.nodes-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
}

.nodes-table th,
.nodes-table td {
  padding: 10px 12px;
  border-bottom: 1px solid var(--portal-border);
  text-align: left;
  vertical-align: top;
}

.nodes-table th {
  background: var(--portal-surface-subtle);
  color: var(--portal-muted);
}

.mono {
  display: block;
  margin-top: 2px;
  font-family: Consolas, monospace;
  font-size: 11.5px;
  color: var(--portal-muted);
}

.node-note {
  display: block;
  margin-top: 2px;
  font-size: 11.5px;
  color: var(--portal-muted);
}

.weight-pill {
  font-size: 11.5px;
  color: var(--portal-muted);
  white-space: nowrap;
}

.ready-cell,
.nodes-table .ui-btn {
  white-space: nowrap;
}

.node-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
</style>
