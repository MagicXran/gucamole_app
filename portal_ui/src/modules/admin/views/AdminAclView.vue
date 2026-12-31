<template>
  <section class="admin-ops-view">
    <header class="admin-ops-view__header">
      <div>
        <h1>权限管理</h1>
        <p>支持按应用批量授权与全局权限矩阵切换，变更后自动失效旧 Guacamole 会话缓存。</p>
      </div>
      <div class="admin-acl__toolbar">
        <div class="admin-acl__mode" role="group" aria-label="授权视图切换">
          <button
            type="button"
            :class="{ 'admin-acl__mode-btn--active': viewMode === 'matrix' }"
            data-testid="admin-acl-mode-matrix"
            @click="viewMode = 'matrix'"
          >
            权限矩阵
          </button>
          <button
            type="button"
            :class="{ 'admin-acl__mode-btn--active': viewMode === 'by-app' }"
            data-testid="admin-acl-mode-by-app"
            @click="viewMode = 'by-app'"
          >
            按应用批量授权
          </button>
        </div>
        <button
          v-if="users.length && apps.length && viewMode === 'matrix'"
          type="button"
          class="ui-btn ui-btn--primary"
          data-testid="admin-acl-save"
          :disabled="saving"
          @click="saveAcl"
        >
          {{ saving ? '保存中...' : '保存权限' }}
        </button>
      </div>
    </header>

    <div v-if="errorMessage" class="admin-ops-view__state admin-ops-view__state--error">{{ errorMessage }}</div>
    <div v-if="successMessage" class="admin-acl__success">{{ successMessage }}</div>
    <div v-if="loading" class="admin-ops-view__state">权限加载中...</div>
    <div v-else-if="users.length === 0 || apps.length === 0" class="admin-ops-view__state">暂无活跃用户或应用</div>

    <template v-else-if="viewMode === 'matrix'">
      <div class="admin-acl__table-wrap">
        <table class="admin-ops-view__table admin-acl__table">
          <thead>
            <tr>
              <th>用户 \ 应用</th>
              <th v-for="app in apps" :key="app.id">{{ app.name }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="user in users" :key="user.id">
              <td>
                <strong>{{ user.display_name || user.username }}</strong>
                <span v-if="user.department" class="admin-acl__dept">{{ user.department }}</span>
              </td>
              <td v-for="app in apps" :key="app.id">
                <input
                  type="checkbox"
                  :checked="hasAcl(user.id, app.id)"
                  :data-testid="`admin-acl-user-${user.id}-app-${app.id}`"
                  @change="toggleAcl(user.id, app.id, $event)"
                >
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </template>

    <div v-else class="admin-acl__split">
      <aside class="admin-acl__app-list" aria-label="应用列表">
        <button
          v-for="app in apps"
          :key="app.id"
          type="button"
          class="admin-acl__app-item"
          :class="{ 'admin-acl__app-item--active': selectedAppId === app.id }"
          :data-testid="`admin-acl-select-app-${app.id}`"
          @click="selectedAppId = app.id"
        >
          <span>{{ app.name }}</span>
          <small class="ui-tabular">{{ countUsersForApp(app.id) }} 人</small>
        </button>
      </aside>

      <div v-if="selectedApp" class="admin-acl__assign-panel">
        <header class="admin-acl__assign-head">
          <div>
            <h2>{{ selectedApp.name }} · 已授权用户</h2>
            <p>勾选允许访问此仿真软件的成员，保存时一次提交生效。</p>
          </div>
          <button
            type="button"
            class="ui-btn ui-btn--primary"
            data-testid="admin-acl-app-save"
            :disabled="saving"
            @click="saveSelectedAppAcl"
          >
            {{ saving ? '保存中...' : '保存该应用授权' }}
          </button>
        </header>
        <div class="admin-acl__user-grid">
          <label v-for="user in users" :key="user.id" class="admin-acl__user-check">
            <input
              type="checkbox"
              :checked="hasAcl(user.id, selectedApp.id)"
              @change="toggleAcl(user.id, selectedApp.id, $event)"
            >
            <span>
              <strong>{{ user.display_name || user.username }}</strong>
              <small>{{ user.username }}{{ user.department ? ` · ${user.department}` : '' }}</small>
            </span>
          </label>
        </div>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  getAdminUserAcl,
  listAdminUsers,
  updateAdminAppAcl,
  updateAdminUserAcl,
} from '@/modules/admin/services/api/access'
import { listAdminApps } from '@/modules/admin/services/api/apps'
import type { AdminUserRecord } from '@/modules/admin/types/access'
import type { AdminAppRecord } from '@/modules/admin/types/apps'

const users = ref<AdminUserRecord[]>([])
const apps = ref<AdminAppRecord[]>([])
const aclMap = ref<Record<number, number[]>>({})
const viewMode = ref<'matrix' | 'by-app'>('matrix')
const selectedAppId = ref<number | null>(null)
const loading = ref(false)
const saving = ref(false)
const errorMessage = ref('')
const successMessage = ref('')

const selectedApp = computed(() => apps.value.find((app) => app.id === selectedAppId.value) ?? apps.value[0] ?? null)

function hasAcl(userId: number, appId: number) {
  return (aclMap.value[userId] || []).includes(appId)
}

function countUsersForApp(appId: number) {
  return users.value.filter((user) => hasAcl(user.id, appId)).length
}

function toggleAcl(userId: number, appId: number, event: Event) {
  const checked = (event.target as HTMLInputElement).checked
  const current = new Set(aclMap.value[userId] || [])
  if (checked) current.add(appId)
  else current.delete(appId)
  aclMap.value = {
    ...aclMap.value,
    [userId]: [...current].sort((left, right) => left - right),
  }
}

async function loadAcl() {
  loading.value = true
  errorMessage.value = ''
  successMessage.value = ''
  try {
    const [usersResponse, appsResponse] = await Promise.all([listAdminUsers(), listAdminApps()])
    users.value = usersResponse.data.filter((user) => user.is_active)
    apps.value = appsResponse.data.filter((app) => app.is_active)
    if (apps.value.length > 0 && selectedAppId.value === null) {
      selectedAppId.value = apps.value[0].id
    }
    const entries = await Promise.all(
      users.value.map(async (user) => {
        const response = await getAdminUserAcl(user.id)
        return [user.id, response.data.app_ids] as const
      }),
    )
    aclMap.value = Object.fromEntries(entries)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '加载权限失败'
  } finally {
    loading.value = false
  }
}

async function saveAcl() {
  saving.value = true
  errorMessage.value = ''
  successMessage.value = ''
  try {
    for (const user of users.value) {
      await updateAdminUserAcl(user.id, { app_ids: aclMap.value[user.id] || [] })
    }
    successMessage.value = '权限矩阵已保存并刷新会话缓存'
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '保存权限失败'
  } finally {
    saving.value = false
  }
}

async function saveSelectedAppAcl() {
  if (!selectedApp.value) return
  saving.value = true
  errorMessage.value = ''
  successMessage.value = ''
  try {
    const assignedUserIds = users.value
      .filter((user) => hasAcl(user.id, selectedApp.value!.id))
      .map((user) => user.id)
    await updateAdminAppAcl(selectedApp.value.id, { user_ids: assignedUserIds })
    successMessage.value = `已更新「${selectedApp.value.name}」的 ${assignedUserIds.length} 位授权成员`
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '保存应用授权失败'
  } finally {
    saving.value = false
  }
}

onMounted(() => {
  void loadAcl()
})
</script>

<style scoped>
@import './admin-ops.css';

.admin-acl__toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
}

.admin-acl__mode {
  display: inline-flex;
  padding: 2px;
  border-radius: var(--portal-radius-md);
  border: 1px solid var(--portal-border);
  background: var(--portal-surface-subtle);
}

.admin-acl__mode button {
  min-height: 30px;
  border: none;
  background: transparent;
  color: var(--portal-body);
}

.admin-acl__mode-btn--active {
  background: var(--portal-surface) !important;
  color: var(--portal-primary) !important;
  box-shadow: var(--portal-shadow-xs);
}

.admin-acl__success {
  padding: 10px 14px;
  border-radius: var(--portal-radius-md);
  border: 1px solid var(--portal-success-border);
  background: var(--portal-success-surface);
  color: var(--portal-success);
  font-size: 13px;
  font-weight: 600;
}

.admin-acl__table-wrap {
  overflow-x: auto;
}

.admin-acl__table th,
.admin-acl__table td {
  text-align: center;
}

.admin-acl__table th:first-child,
.admin-acl__table td:first-child {
  text-align: left;
  white-space: nowrap;
}

.admin-acl__dept {
  margin-left: 6px;
  font-size: 12px;
  color: var(--portal-muted);
}

.admin-acl__split {
  display: grid;
  grid-template-columns: minmax(210px, 260px) minmax(0, 1fr);
  gap: 16px;
}

.admin-acl__app-list {
  display: grid;
  align-content: start;
  gap: 6px;
}

.admin-acl__app-item {
  display: flex;
  justify-content: space-between;
  align-items: center;
  width: 100%;
  min-height: 38px;
  padding: 0 12px;
  text-align: left;
}

.admin-acl__app-item--active {
  border-color: var(--portal-primary);
  background: var(--portal-primary-soft);
  color: var(--portal-primary);
}

.admin-acl__assign-panel {
  display: grid;
  align-content: start;
  gap: 14px;
  padding: 16px;
  border-radius: var(--portal-radius-md);
  border: 1px solid var(--portal-border);
  background: var(--portal-surface-subtle);
}

.admin-acl__assign-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
}

.admin-acl__assign-head h2,
.admin-acl__assign-head p {
  margin: 0;
}

.admin-acl__assign-head h2 {
  font-size: 16px;
}

.admin-acl__assign-head p {
  margin-top: 3px;
  font-size: 12.5px;
  color: var(--portal-muted);
}

.admin-acl__user-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(210px, 1fr));
  gap: 10px;
}

.admin-acl__user-check {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 10px 12px;
  border: 1px solid var(--portal-border);
  border-radius: var(--portal-radius-md);
  background: var(--portal-surface);
  cursor: pointer;
}

.admin-acl__user-check:has(:checked) {
  border-color: var(--portal-primary);
  background: var(--portal-primary-soft);
}

.admin-acl__user-check strong {
  display: block;
  font-size: 13.5px;
}

.admin-acl__user-check small {
  color: var(--portal-muted);
  font-size: 12px;
}
</style>
