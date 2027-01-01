<template>
  <section class="timeline-admin" data-testid="admin-platform-timeline-panel">
    <header class="timeline-admin__header">
      <div>
        <h2>平台版本时间线与 SDK 发布</h2>
        <p>每次平台迭代在此新增版本说明与配套下载资产，工程师在「仿真 SDK → 平台 SDK」实时可见。</p>
      </div>
      <button type="button" class="ui-btn ui-btn--primary" data-testid="admin-sdk-open-create" @click="showCreate = !showCreate">
        {{ showCreate ? '收起表单' : '发布新版本' }}
      </button>
    </header>

    <div v-if="errorMessage" class="timeline-admin__alert timeline-admin__alert--error">{{ errorMessage }}</div>
    <div v-if="successMessage" class="timeline-admin__alert timeline-admin__alert--success">{{ successMessage }}</div>

    <form v-if="showCreate" class="timeline-admin__form" @submit.prevent="submitCreate">
      <div class="form-row">
        <label>
          <span>版本号</span>
          <input v-model.trim="createForm.version" type="text" required placeholder="例如 2.1.0" data-testid="admin-sdk-version-input">
        </label>
        <label>
          <span>发布时间（可选）</span>
          <input v-model.trim="createForm.released_at" type="text" placeholder="YYYY-MM-DD HH:MM:SS">
        </label>
        <label>
          <span>变更标签（逗号分隔）</span>
          <input v-model.trim="createForm.tagsText" type="text" placeholder="新增能力, SDK 协议, 性能优化">
        </label>
      </div>
      <label class="form-block">
        <span>迭代说明</span>
        <textarea v-model.trim="createForm.release_notes" rows="3" placeholder="说明本次平台升级新增功能与接口兼容性变更..." data-testid="admin-sdk-notes-input" />
      </label>
      <label class="form-check">
        <input v-model="createForm.is_current_platform" type="checkbox" data-testid="admin-sdk-current-checkbox">
        <span>标记为当前生产运行版本</span>
      </label>
      <div class="form-actions">
        <button type="submit" class="ui-btn ui-btn--primary" :disabled="submitting" data-testid="admin-sdk-create-submit">
          {{ submitting ? '发布中...' : '确认发布' }}
        </button>
      </div>
    </form>

    <div v-if="loading" class="timeline-admin__loading">加载中...</div>
    <table v-else class="timeline-admin__table">
      <thead>
        <tr>
          <th>版本</th>
          <th>标签</th>
          <th>说明</th>
          <th>发布日期</th>
          <th>状态</th>
          <th>操作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-if="items.length === 0">
          <td colspan="6">暂无版本节点</td>
        </tr>
        <tr v-for="item in items" :key="item.id">
          <td>
            <strong>v{{ item.version.replace(/^v/i, '') }}</strong>
          </td>
          <td>{{ (item.change_tags || []).join(' / ') || '-' }}</td>
          <td class="notes-cell">{{ item.release_notes || '-' }}</td>
          <td class="ui-tabular">{{ item.released_at || '-' }}</td>
          <td>{{ item.is_current_platform ? '当前运行' : '历史版本' }}</td>
          <td>
            <button
              v-if="!item.is_current_platform"
              type="button"
              class="ui-btn"
              @click="markCurrent(item.id)"
            >
              设为当前
            </button>
          </td>
        </tr>
      </tbody>
    </table>
  </section>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'

import {
  createAdminPlatformVersion,
  getAdminPlatformTimeline,
  updateAdminPlatformVersion,
} from '@/modules/sdk/services/api/sdk'
import type { SdkVersion } from '@/modules/sdk/types/sdk'

const loading = ref(false)
const submitting = ref(false)
const showCreate = ref(false)
const errorMessage = ref('')
const successMessage = ref('')
const items = ref<SdkVersion[]>([])

const createForm = reactive({
  version: '',
  released_at: '',
  tagsText: '新增能力',
  release_notes: '',
  is_current_platform: true,
})

async function loadItems() {
  loading.value = true
  errorMessage.value = ''
  try {
    const response = await getAdminPlatformTimeline()
    items.value = response.data.items || []
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '加载平台版本失败'
  } finally {
    loading.value = false
  }
}

async function submitCreate() {
  submitting.value = true
  errorMessage.value = ''
  successMessage.value = ''
  try {
    const tags = createForm.tagsText
      .split(/[，,]/)
      .map((item) => item.trim())
      .filter(Boolean)
    await createAdminPlatformVersion({
      version: createForm.version,
      release_notes: createForm.release_notes,
      change_tags: tags,
      is_current_platform: createForm.is_current_platform,
      released_at: createForm.released_at || null,
    })
    createForm.version = ''
    createForm.released_at = ''
    createForm.release_notes = ''
    showCreate.value = false
    successMessage.value = '平台版本节点已发布。'
    await loadItems()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '发布失败'
  } finally {
    submitting.value = false
  }
}

async function markCurrent(versionId: number) {
  errorMessage.value = ''
  successMessage.value = ''
  try {
    await updateAdminPlatformVersion(versionId, { is_current_platform: true })
    successMessage.value = '已更新当前生产版本标记。'
    await loadItems()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '更新失败'
  }
}

onMounted(() => {
  void loadItems()
})
</script>

<style scoped>
.timeline-admin {
  display: grid;
  gap: 16px;
}

.timeline-admin__header {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
}

.timeline-admin__header h2 {
  margin: 0;
  font-size: 17px;
  font-weight: 700;
}

.timeline-admin__header p {
  margin: 4px 0 0;
  font-size: 13px;
  color: var(--portal-muted);
}

.timeline-admin__alert {
  padding: 10px 12px;
  border-radius: var(--portal-radius-sm);
  font-size: 13px;
}

.timeline-admin__alert--error {
  border: 1px solid var(--portal-danger-border);
  background: var(--portal-danger-surface);
  color: var(--portal-danger);
}

.timeline-admin__alert--success {
  border: 1px solid var(--portal-success-border);
  background: var(--portal-success-surface);
  color: var(--portal-success);
}

.timeline-admin__form {
  display: grid;
  gap: 12px;
  padding: 16px;
  border: 1px solid var(--portal-border);
  border-radius: var(--portal-radius-md);
  background: var(--portal-surface-subtle);
}

.form-row {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
}

@media (max-width: 820px) {
  .form-row {
    grid-template-columns: 1fr;
  }
}

.form-row label,
.form-block {
  display: grid;
  gap: 4px;
  font-size: 12.5px;
  color: var(--portal-body);
}

.form-row input,
.form-block textarea {
  padding: 8px 10px;
  border: 1px solid var(--portal-border-strong);
  border-radius: var(--portal-radius-sm);
  background: var(--portal-surface);
  color: var(--portal-ink);
  font: inherit;
}

.form-check {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
}

.form-actions {
  display: flex;
  justify-content: flex-end;
}

.timeline-admin__loading {
  color: var(--portal-muted);
  font-size: 13px;
}

.timeline-admin__table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
}

.timeline-admin__table th,
.timeline-admin__table td {
  padding: 10px 12px;
  border-bottom: 1px solid var(--portal-border);
  text-align: left;
  vertical-align: top;
}

.timeline-admin__table th {
  background: var(--portal-surface-subtle);
  color: var(--portal-muted);
  font-weight: 600;
}

.notes-cell {
  max-width: 380px;
  white-space: pre-wrap;
}
</style>
