<template>
  <section class="policy-card" data-testid="admin-user-app-policy-card">
    <header class="policy-card__header">
      <div>
        <h2>自研 App 全局管控策略</h2>
        <p>控制应用防重名、防重复安装包、同一应用多版本共存方式及旧包自动排空清理，保存后立即生效。</p>
      </div>
      <div class="policy-card__badges">
        <span class="policy-badge" data-testid="app-policy-dup-summary">
          重名：{{ form.disallow_duplicate_name ? (form.duplicate_name_scope === 'global' ? '全局禁止' : '同分类禁止') : '允许' }}
        </span>
        <span class="policy-badge" data-testid="app-policy-version-summary">
          版本：{{ coexistenceLabel }}
        </span>
      </div>
    </header>

    <div v-if="errorMessage" class="policy-alert policy-alert--error" role="alert" data-testid="app-policy-error">
      {{ errorMessage }}
    </div>
    <div v-if="successMessage" class="policy-alert policy-alert--success" role="status" data-testid="app-policy-success">
      {{ successMessage }}
    </div>

    <div v-if="loading" class="policy-card__loading">策略加载中...</div>
    <div v-else class="policy-card__grid">
      <div class="policy-group">
        <h3>重复上传管控</h3>
        <label class="policy-switch">
          <input
            v-model="form.disallow_duplicate_name"
            type="checkbox"
            data-testid="app-policy-disallow-dup-name"
          >
          <span>禁止重复 App 名称（忽略首尾空格与大小写）</span>
        </label>

        <div v-if="form.disallow_duplicate_name" class="policy-field">
          <label for="dup-name-scope">判重范围</label>
          <select
            id="dup-name-scope"
            v-model="form.duplicate_name_scope"
            data-testid="app-policy-dup-name-scope"
          >
            <option value="global">全平台全局唯一</option>
            <option value="category">仅在同一业务分类内唯一</option>
          </select>
        </div>

        <label class="policy-switch">
          <input
            v-model="form.disallow_duplicate_artifact"
            type="checkbox"
            data-testid="app-policy-disallow-dup-artifact"
          >
          <span>禁止重复安装包（SHA-256 指纹）与重复外部 URL</span>
        </label>
      </div>

      <div class="policy-group">
        <h3>多版本共存与清理策略</h3>
        <fieldset class="policy-radios">
          <legend>同一 App 多版本策略</legend>
          <label>
            <input
              v-model="form.version_coexistence_mode"
              type="radio"
              value="single_replace"
              data-testid="app-policy-mode-single-replace"
            >
            <span>不允许多版本共存（新版本过审自动替换旧版并归档，推荐）</span>
          </label>
          <label>
            <input
              v-model="form.version_coexistence_mode"
              type="radio"
              value="strict_overwrite"
              data-testid="app-policy-mode-strict-overwrite"
            >
            <span>严格单版本原位覆盖（不保留历史版本，重提后待审生效）</span>
          </label>
          <label>
            <input
              v-model="form.version_coexistence_mode"
              type="radio"
              value="multi_active"
              data-testid="app-policy-mode-multi-active"
            >
            <span>允许多版本并存（广场启动卡片可切换版本）</span>
          </label>
        </fieldset>

        <label class="policy-switch">
          <input
            v-model="form.auto_purge_superseded_packages"
            type="checkbox"
            data-testid="app-policy-auto-purge"
          >
          <span>被替换旧包在零活跃任务后自动物理清理释放磁盘</span>
        </label>
      </div>

      <div class="policy-group policy-group--wide">
        <h3>审核免审例外</h3>
        <label class="policy-switch">
          <input
            v-model="form.private_h5_auto_publish"
            type="checkbox"
            data-testid="app-policy-private-h5-auto"
          >
          <span>允许“仅自己私用”的纯前端 H5 静态包免审自动上架（默认关闭，跨源沙箱启用后可按需打开）</span>
        </label>
      </div>
    </div>

    <footer class="policy-card__footer">
      <span class="policy-card__meta">
        <template v-if="meta.updated_at">
          最近更新：{{ meta.updated_at }}（{{ meta.updated_by || '-' }}）
        </template>
        <template v-else>当前使用系统默认管控策略</template>
      </span>
      <button
        type="button"
        class="ui-btn ui-btn--primary"
        :disabled="loading || saving"
        data-testid="app-policy-save"
        @click="savePolicies"
      >
        {{ saving ? '保存中...' : '保存管控策略' }}
      </button>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'

import { getAdminUserAppPolicies, updateAdminUserAppPolicies } from '@/modules/admin/services/api/appPolicy'
import type { UserAppPolicyPayload, UserAppPolicyRecord } from '@/modules/admin/types/appPolicy'

const loading = ref(false)
const saving = ref(false)
const errorMessage = ref('')
const successMessage = ref('')

const form = reactive<UserAppPolicyPayload>({
  disallow_duplicate_name: true,
  duplicate_name_scope: 'global',
  disallow_duplicate_artifact: true,
  version_coexistence_mode: 'single_replace',
  auto_purge_superseded_packages: true,
  private_h5_auto_publish: false,
})

const meta = reactive<{ updated_by: string | null; updated_at: string | null }>({
  updated_by: null,
  updated_at: null,
})

const coexistenceLabel = computed(() => {
  if (form.version_coexistence_mode === 'strict_overwrite') return '原位覆盖'
  if (form.version_coexistence_mode === 'multi_active') return '允许并存'
  return '新版本自动替换'
})

function applyRecord(record: UserAppPolicyRecord) {
  form.disallow_duplicate_name = Boolean(record.disallow_duplicate_name)
  form.duplicate_name_scope = record.duplicate_name_scope === 'category' ? 'category' : 'global'
  form.disallow_duplicate_artifact = Boolean(record.disallow_duplicate_artifact)
  if (
    record.version_coexistence_mode === 'strict_overwrite' ||
    record.version_coexistence_mode === 'multi_active'
  ) {
    form.version_coexistence_mode = record.version_coexistence_mode
  } else {
    form.version_coexistence_mode = 'single_replace'
  }
  form.auto_purge_superseded_packages = Boolean(record.auto_purge_superseded_packages)
  form.private_h5_auto_publish = Boolean(record.private_h5_auto_publish)
  meta.updated_by = record.updated_by || null
  meta.updated_at = record.updated_at || null
}

async function loadPolicies() {
  loading.value = true
  errorMessage.value = ''
  try {
    const response = await getAdminUserAppPolicies()
    applyRecord(response.data)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '策略加载失败'
  } finally {
    loading.value = false
  }
}

async function savePolicies() {
  saving.value = true
  errorMessage.value = ''
  successMessage.value = ''
  try {
    const response = await updateAdminUserAppPolicies({ ...form })
    applyRecord(response.data)
    successMessage.value = '管控策略已保存并即时生效。'
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '策略保存失败'
  } finally {
    saving.value = false
  }
}

onMounted(() => {
  void loadPolicies()
})
</script>

<style scoped>
.policy-card {
  display: grid;
  gap: 16px;
  padding: 20px;
  border: 1px solid var(--portal-border);
  border-radius: var(--portal-radius-lg);
  background: var(--portal-surface);
}

.policy-card__header {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
}

.policy-card__header h2 {
  margin: 0;
  font-size: 17px;
  font-weight: 700;
}

.policy-card__header p {
  margin: 4px 0 0;
  font-size: 13px;
  color: var(--portal-muted);
}

.policy-card__badges {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.policy-badge {
  padding: 4px 10px;
  border-radius: 999px;
  border: 1px solid var(--portal-primary-border);
  background: var(--portal-primary-soft);
  color: var(--portal-primary);
  font-size: 12px;
  font-weight: 600;
}

.policy-alert {
  padding: 10px 12px;
  border-radius: var(--portal-radius-sm);
  font-size: 13px;
}

.policy-alert--error {
  border: 1px solid var(--portal-danger-border);
  background: var(--portal-danger-surface);
  color: var(--portal-danger);
}

.policy-alert--success {
  border: 1px solid var(--portal-success-border);
  background: var(--portal-success-surface);
  color: var(--portal-success);
}

.policy-card__loading {
  padding: 16px;
  color: var(--portal-muted);
  font-size: 13px;
}

.policy-card__grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 14px;
}

@media (max-width: 820px) {
  .policy-card__grid {
    grid-template-columns: 1fr;
  }
}

.policy-group {
  display: grid;
  align-content: start;
  gap: 10px;
  padding: 14px;
  border: 1px solid var(--portal-border);
  border-radius: var(--portal-radius-md);
  background: var(--portal-surface-subtle);
}

.policy-group--wide {
  grid-column: 1 / -1;
}

.policy-group h3 {
  margin: 0;
  font-size: 14px;
  font-weight: 700;
}

.policy-switch {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  font-size: 13px;
  color: var(--portal-body);
  cursor: pointer;
}

.policy-field {
  display: grid;
  gap: 4px;
  padding-left: 22px;
  font-size: 12.5px;
}

.policy-field select {
  max-width: 280px;
  min-height: 34px;
  padding: 0 10px;
  border: 1px solid var(--portal-border-strong);
  border-radius: var(--portal-radius-sm);
  background: var(--portal-surface);
  color: var(--portal-ink);
}

.policy-radios {
  display: grid;
  gap: 8px;
  margin: 0;
  padding: 0;
  border: none;
}

.policy-radios legend {
  margin-bottom: 4px;
  font-size: 12.5px;
  font-weight: 600;
  color: var(--portal-body);
}

.policy-radios label {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  font-size: 13px;
  color: var(--portal-body);
  cursor: pointer;
}

.policy-card__footer {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  padding-top: 8px;
  border-top: 1px solid var(--portal-border);
}

.policy-card__meta {
  font-size: 12px;
  color: var(--portal-muted);
}
</style>
