<template>
  <section class="admin-ops-view">
    <header class="admin-ops-view__header">
      <div>
        <h1>容量池</h1>
        <p>池级并发、自动放行、ready 宽限、失联/空闲回收策略，以及无容量池应用的全局窗口保持时长。</p>
      </div>
      <button type="button" data-testid="admin-pool-create" @click="openCreate">新建容量池</button>
    </header>

    <section class="admin-policy-card" data-testid="admin-session-policy-card">
      <header class="admin-policy-card__header">
        <div>
          <h2>无容量池应用 · 窗口保持策略</h2>
          <p>
            直接作用于所有未绑定容量池的独立应用（如 freecad、Fluent 等），保存后立即生效，无需重启服务。
            长时间仿真且不想自动关闭时，请勾选“永不自动回收”；若用户登录态（8 小时）过期后仍挂机计算，建议保持“失联回收”也为永不自动回收。
          </p>
        </div>
        <div class="admin-policy-card__badges">
          <span class="admin-policy-card__badge" data-testid="policy-idle-summary">
            空闲：{{ formatRetention(policyMeta.orphan_idle_timeout_seconds) }}
          </span>
          <span class="admin-policy-card__badge" data-testid="policy-stale-summary">
            失联：{{ formatRetention(policyMeta.orphan_stale_timeout_seconds) }}
          </span>
        </div>
      </header>

      <div v-if="policyError" class="admin-ops-view__state admin-ops-view__state--error" data-testid="policy-error">
        {{ policyError }}
      </div>
      <div v-if="policySuccess" class="admin-policy-card__success" data-testid="policy-success">
        {{ policySuccess }}
      </div>

      <div class="admin-policy-card__grid">
        <div class="admin-policy-card__field">
          <span class="admin-policy-card__label">空闲自动回收时长（无鼠标/键盘操作）</span>
          <label class="admin-pools__checkbox">
            <input
              v-model="policyForm.idleUnlimited"
              type="checkbox"
              data-testid="policy-idle-unlimited"
            >
            <span>永不自动关闭（推荐用于长时间仿真）</span>
          </label>
          <div v-if="!policyForm.idleUnlimited" class="admin-policy-card__duration">
            <input
              v-model.number="policyForm.idleValue"
              type="number"
              min="1"
              step="1"
              data-testid="policy-idle-value"
            >
            <select v-model.number="policyForm.idleUnit" data-testid="policy-idle-unit">
              <option :value="60">分钟</option>
              <option :value="3600">小时</option>
              <option :value="86400">天</option>
              <option :value="1">秒</option>
            </select>
          </div>
        </div>

        <div class="admin-policy-card__field">
          <span class="admin-policy-card__label">失联心跳回收时长（断网/崩溃/标签冻结）</span>
          <label class="admin-pools__checkbox">
            <input
              v-model="policyForm.staleUnlimited"
              type="checkbox"
              data-testid="policy-stale-unlimited"
            >
            <span>永不按失联回收（推荐用于 &gt;8 小时仿真）</span>
          </label>
          <div v-if="!policyForm.staleUnlimited" class="admin-policy-card__duration">
            <input
              v-model.number="policyForm.staleValue"
              type="number"
              min="1"
              step="1"
              data-testid="policy-stale-value"
            >
            <select v-model.number="policyForm.staleUnit" data-testid="policy-stale-unit">
              <option :value="60">分钟</option>
              <option :value="3600">小时</option>
              <option :value="86400">天</option>
              <option :value="1">秒</option>
            </select>
          </div>
        </div>
      </div>

      <footer class="admin-policy-card__footer">
        <span class="admin-policy-card__meta">
          <template v-if="policyMeta.updated_at">
            最近更新：{{ policyMeta.updated_at }}（{{ policyMeta.updated_by || '-' }}）
          </template>
          <template v-else>当前使用系统默认策略</template>
        </span>
        <button
          type="button"
          data-testid="policy-save"
          :disabled="policySaving || policyLoading"
          @click="submitPolicy"
        >
          {{ policySaving ? '保存中...' : '保存策略' }}
        </button>
      </footer>
    </section>

    <div v-if="errorMessage" class="admin-ops-view__state admin-ops-view__state--error">{{ errorMessage }}</div>
    <div v-else-if="loading" class="admin-ops-view__state">容量池加载中...</div>
    <table v-else class="admin-ops-view__table">
      <thead>
        <tr>
          <th>ID</th>
          <th>名称</th>
          <th>容量</th>
          <th>运行中</th>
          <th>排队中</th>
          <th>自动放行</th>
          <th>回收策略</th>
          <th>状态</th>
          <th>操作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-if="pools.length === 0">
          <td colspan="9">暂无容量池（当前所有应用均遵循上方全局窗口保持策略）</td>
        </tr>
        <tr v-for="pool in pools" :key="pool.id">
          <td>{{ pool.id }}</td>
          <td>{{ pool.name }}</td>
          <td>{{ pool.max_concurrent }}</td>
          <td>{{ pool.active_count }}</td>
          <td>{{ pool.queued_count }}</td>
          <td>{{ pool.auto_dispatch_enabled ? '启用' : '禁用' }}</td>
          <td>ready {{ pool.dispatch_grace_seconds }}s · 失联 {{ pool.stale_timeout_seconds }}s · 空闲 {{ pool.idle_timeout_seconds ? `${pool.idle_timeout_seconds}s` : '不限' }}</td>
          <td>{{ pool.is_active ? '启用' : '禁用' }}</td>
          <td><button type="button" :data-testid="`admin-pool-edit-${pool.id}`" @click="openEdit(pool)">编辑</button></td>
        </tr>
      </tbody>
    </table>

    <div v-if="dialogOpen" class="admin-pools__dialog">
      <div class="admin-pools__panel">
        <header class="admin-pools__panel-header">
          <h2>{{ selectedPool ? '编辑容量池' : '新建容量池' }}</h2>
          <button type="button" @click="closeDialog">关闭</button>
        </header>
        <div class="admin-pools__form">
          <label><span>名称</span><input v-model="form.name" data-testid="admin-pool-name"></label>
          <label><span>图标</span><input v-model="form.icon" data-testid="admin-pool-icon"></label>
          <label><span>总并发上限</span><input v-model.number="form.max_concurrent" type="number" min="1" data-testid="admin-pool-max"></label>
          <label><span>ready 宽限(秒)</span><input v-model.number="form.dispatch_grace_seconds" type="number" min="10" data-testid="admin-pool-grace"></label>
          <label><span>失联回收(秒)</span><input v-model.number="form.stale_timeout_seconds" type="number" min="30" data-testid="admin-pool-stale"></label>
          <label><span>空闲回收(秒, 留空禁用)</span><input v-model="form.idle_timeout_seconds" type="number" data-testid="admin-pool-idle"></label>
          <label class="admin-pools__checkbox"><input v-model="form.auto_dispatch_enabled" type="checkbox" data-testid="admin-pool-auto"><span>启用自动放行</span></label>
          <label class="admin-pools__checkbox"><input v-model="form.is_active" type="checkbox" data-testid="admin-pool-active"><span>启用</span></label>
        </div>
        <section class="admin-pools__attachments">
          <header class="admin-pools__attachments-header">
            <h3>容量池共享附件</h3>
            <p v-if="selectedPool && attachmentsLoading">加载附件中...</p>
            <p v-else-if="!selectedPool">先保存容量池，再维护共享附件。</p>
          </header>
          <AdminPoolAttachmentsEditor
            v-if="selectedPool"
            :model-value="attachments"
            :disabled="saving"
            @update:model-value="attachments = $event"
          />
        </section>
        <footer class="admin-pools__panel-actions">
          <button type="button" @click="closeDialog">取消</button>
          <button type="button" data-testid="admin-pool-submit" :disabled="saving" @click="submitPool">保存</button>
        </footer>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'

import AdminPoolAttachmentsEditor from '@/modules/admin/components/AdminPoolAttachmentsEditor.vue'
import { clonePoolAttachments, emptyPoolAttachments } from '@/modules/admin/stores/apps'
import {
  createAdminPool,
  getAdminPoolAttachments,
  getAdminSessionPolicy,
  listAdminPools,
  replaceAdminPoolAttachments,
  updateAdminPool,
  updateAdminSessionPolicy,
} from '@/modules/admin/services/api/pools'
import type { PoolAttachments } from '@/modules/admin/types/apps'
import type { AdminPoolPayload, AdminPoolRecord, AdminSessionPolicyRecord } from '@/modules/admin/types/pools'

const MIN_POLICY_SECONDS = 60
const MAX_POLICY_SECONDS = 2592000

const pools = ref<AdminPoolRecord[]>([])
const loading = ref(false)
const saving = ref(false)
const errorMessage = ref('')
const dialogOpen = ref(false)
const selectedPool = ref<AdminPoolRecord | null>(null)
const attachmentsLoading = ref(false)
const attachments = ref<PoolAttachments>(emptyPoolAttachments())

const policyLoading = ref(false)
const policySaving = ref(false)
const policyError = ref('')
const policySuccess = ref('')
const policyMeta = ref<AdminSessionPolicyRecord>({
  orphan_idle_timeout_seconds: 0,
  orphan_stale_timeout_seconds: 0,
  updated_by: null,
  updated_at: null,
})

const policyForm = reactive({
  idleUnlimited: true,
  idleValue: 2,
  idleUnit: 3600,
  staleUnlimited: true,
  staleValue: 10,
  staleUnit: 60,
})

const form = reactive({
  name: '',
  icon: 'desktop',
  max_concurrent: 1,
  auto_dispatch_enabled: true,
  dispatch_grace_seconds: 120,
  stale_timeout_seconds: 120,
  idle_timeout_seconds: '' as string | number,
  is_active: true,
})

function splitDuration(seconds: number): { value: number; unit: number } {
  if (seconds > 0 && seconds % 86400 === 0) return { value: seconds / 86400, unit: 86400 }
  if (seconds > 0 && seconds % 3600 === 0) return { value: seconds / 3600, unit: 3600 }
  if (seconds > 0 && seconds % 60 === 0) return { value: seconds / 60, unit: 60 }
  return { value: Math.max(1, seconds), unit: 1 }
}

function formatRetention(seconds: number): string {
  if (!seconds || seconds <= 0) return '永不自动回收'
  const { value, unit } = splitDuration(seconds)
  const label = unit === 86400 ? '天' : unit === 3600 ? '小时' : unit === 60 ? '分钟' : '秒'
  return `${value} ${label}（${seconds}s）`
}

function applyPolicy(record: AdminSessionPolicyRecord) {
  policyMeta.value = {
    orphan_idle_timeout_seconds: Number(record.orphan_idle_timeout_seconds) || 0,
    orphan_stale_timeout_seconds: Number(record.orphan_stale_timeout_seconds) || 0,
    updated_by: record.updated_by || null,
    updated_at: record.updated_at || null,
  }
  if (policyMeta.value.orphan_idle_timeout_seconds <= 0) {
    policyForm.idleUnlimited = true
  } else {
    policyForm.idleUnlimited = false
    const parts = splitDuration(policyMeta.value.orphan_idle_timeout_seconds)
    policyForm.idleValue = parts.value
    policyForm.idleUnit = parts.unit
  }
  if (policyMeta.value.orphan_stale_timeout_seconds <= 0) {
    policyForm.staleUnlimited = true
  } else {
    policyForm.staleUnlimited = false
    const parts = splitDuration(policyMeta.value.orphan_stale_timeout_seconds)
    policyForm.staleValue = parts.value
    policyForm.staleUnit = parts.unit
  }
}

function resolveDurationSeconds(label: string, unlimited: boolean, value: number, unit: number): number {
  if (unlimited) return 0
  const numericValue = Number(value)
  if (!Number.isFinite(numericValue) || numericValue <= 0) {
    throw new Error(`${label}必须大于 0`)
  }
  const seconds = Math.round(numericValue * Number(unit))
  if (seconds < MIN_POLICY_SECONDS || seconds > MAX_POLICY_SECONDS) {
    throw new Error(`${label}需在 1 分钟（60 秒）到 30 天（2592000 秒）之间`)
  }
  return seconds
}

async function loadSessionPolicy() {
  policyLoading.value = true
  policyError.value = ''
  try {
    const response = await getAdminSessionPolicy()
    applyPolicy(response.data)
  } catch (error) {
    policyError.value = error instanceof Error ? error.message : '加载窗口保持策略失败'
  } finally {
    policyLoading.value = false
  }
}

async function submitPolicy() {
  policyError.value = ''
  policySuccess.value = ''
  let idleSeconds = 0
  let staleSeconds = 0
  try {
    idleSeconds = resolveDurationSeconds('空闲自动回收时长', policyForm.idleUnlimited, policyForm.idleValue, policyForm.idleUnit)
    staleSeconds = resolveDurationSeconds('失联心跳回收时长', policyForm.staleUnlimited, policyForm.staleValue, policyForm.staleUnit)
  } catch (error) {
    policyError.value = error instanceof Error ? error.message : '策略参数无效'
    return
  }

  policySaving.value = true
  try {
    const response = await updateAdminSessionPolicy({
      orphan_idle_timeout_seconds: idleSeconds,
      orphan_stale_timeout_seconds: staleSeconds,
    })
    applyPolicy(response.data)
    policySuccess.value = '已保存并立即生效'
  } catch (error) {
    policyError.value = error instanceof Error ? error.message : '保存窗口保持策略失败'
  } finally {
    policySaving.value = false
  }
}

function fillForm(pool: AdminPoolRecord | null) {
  form.name = pool?.name || ''
  form.icon = pool?.icon || 'desktop'
  form.max_concurrent = pool?.max_concurrent || 1
  form.auto_dispatch_enabled = pool?.auto_dispatch_enabled ?? true
  form.dispatch_grace_seconds = pool?.dispatch_grace_seconds || 120
  form.stale_timeout_seconds = pool?.stale_timeout_seconds || 120
  form.idle_timeout_seconds = pool?.idle_timeout_seconds || ''
  form.is_active = pool?.is_active ?? true
}

function buildPayload(): AdminPoolPayload {
  return {
    name: form.name.trim(),
    icon: form.icon.trim() || 'desktop',
    max_concurrent: Number(form.max_concurrent) || 1,
    auto_dispatch_enabled: form.auto_dispatch_enabled,
    dispatch_grace_seconds: Number(form.dispatch_grace_seconds) || 120,
    stale_timeout_seconds: Number(form.stale_timeout_seconds) || 120,
    idle_timeout_seconds: form.idle_timeout_seconds ? Number(form.idle_timeout_seconds) : null,
    is_active: form.is_active,
  }
}

function openCreate() {
  selectedPool.value = null
  fillForm(null)
  attachments.value = emptyPoolAttachments()
  dialogOpen.value = true
}

async function openEdit(pool: AdminPoolRecord) {
  selectedPool.value = pool
  fillForm(pool)
  attachmentsLoading.value = true
  dialogOpen.value = true
  try {
    const response = await getAdminPoolAttachments(pool.id)
    attachments.value = clonePoolAttachments(response.data)
  } catch {
    attachments.value = emptyPoolAttachments(pool.id)
  } finally {
    attachmentsLoading.value = false
  }
}

function closeDialog() {
  dialogOpen.value = false
  selectedPool.value = null
  attachments.value = emptyPoolAttachments()
  attachmentsLoading.value = false
}

async function loadPools() {
  loading.value = true
  errorMessage.value = ''
  try {
    const response = await listAdminPools()
    pools.value = response.data
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '加载容量池失败'
    pools.value = []
  } finally {
    loading.value = false
  }
}

async function submitPool() {
  saving.value = true
  try {
    const payload = buildPayload()
    if (selectedPool.value) {
      await updateAdminPool(selectedPool.value.id, payload)
      const normalizedAttachments = clonePoolAttachments(attachments.value)
      const attachmentResponse = await replaceAdminPoolAttachments(selectedPool.value.id, normalizedAttachments)
      attachments.value = clonePoolAttachments(attachmentResponse.data)
    } else {
      await createAdminPool(payload)
    }
    await loadPools()
    closeDialog()
  } finally {
    saving.value = false
  }
}

onMounted(() => {
  void loadPools()
  void loadSessionPolicy()
})
</script>

<style scoped>

.admin-policy-card {
  display: grid;
  gap: 14px;
  padding: 18px 20px;
  border: 1px solid var(--portal-color-border);
  border-radius: 18px;
  background: var(--portal-color-page);
}

.admin-policy-card__header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
}

.admin-policy-card__header h2,
.admin-policy-card__header p {
  margin: 0;
}

.admin-policy-card__header p {
  margin-top: 6px;
  color: var(--portal-color-muted);
  font-size: 13px;
  line-height: 1.5;
  max-width: 720px;
}

.admin-policy-card__badges {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.admin-policy-card__badge {
  padding: 5px 10px;
  border-radius: 999px;
  background: var(--portal-color-surface);
  border: 1px solid var(--portal-color-border);
  font-size: 12px;
  white-space: nowrap;
}

.admin-policy-card__grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 14px;
}

.admin-policy-card__field {
  display: grid;
  gap: 8px;
  padding: 12px 14px;
  border-radius: 12px;
  background: var(--portal-color-surface);
  border: 1px solid var(--portal-color-border);
}

.admin-policy-card__label {
  font-weight: 600;
  font-size: 13px;
}

.admin-policy-card__duration {
  display: flex;
  gap: 8px;
  align-items: center;
}

.admin-policy-card__duration input {
  width: 120px;
}

.admin-policy-card__duration select {
  border: 1px solid #cbd5e1;
  border-radius: 10px;
  padding: 9px 10px;
  background: #fff;
}

.admin-policy-card__footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.admin-policy-card__meta {
  font-size: 12px;
  color: var(--portal-color-muted);
}

.admin-policy-card__success {
  padding: 10px 14px;
  border-radius: 12px;
  background: #dcfce7;
  color: #166534;
  font-size: 13px;
}

.admin-pools__dialog {
  position: fixed;
  inset: 0;
  display: grid;
  place-items: center;
  background: rgba(15, 23, 42, 0.45);
  z-index: 20;
}

.admin-pools__panel {
  width: min(760px, calc(100vw - 32px));
  display: grid;
  gap: 16px;
  padding: 24px;
  border-radius: 18px;
  background: #fff;
}

.admin-pools__panel-header,
.admin-pools__panel-actions {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.admin-pools__panel-header h2 {
  margin: 0;
}

.admin-pools__form {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.admin-pools__form label {
  display: grid;
  gap: 6px;
}

.admin-pools__checkbox {
  display: flex !important;
  align-items: center;
  gap: 8px !important;
}

.admin-pools__attachments {
  display: grid;
  gap: 12px;
  padding: 16px;
  border-radius: 14px;
  background: #f8fafc;
}

.admin-pools__attachments-header {
  display: grid;
  gap: 6px;
}

.admin-pools__attachments-header h3,
.admin-pools__attachments-header p {
  margin: 0;
}

input {
  border: 1px solid #cbd5e1;
  border-radius: 10px;
  padding: 9px 10px;
}

@media (max-width: 720px) {
  .admin-policy-card__grid,
  .admin-pools__form {
    grid-template-columns: 1fr;
  }
}
</style>
