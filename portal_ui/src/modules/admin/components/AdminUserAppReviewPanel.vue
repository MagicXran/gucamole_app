<template>
  <section class="review-panel" data-testid="admin-user-app-review-panel">
    <header class="review-panel__head">
      <div>
        <h2>自研 App 审核队列与上下架管理</h2>
        <p>审核提交的仿真资源、仿真 App 与计算工具；支持 Diff 对比、仅通过暂存、通过并立即上架、强制下架。</p>
      </div>
      <div class="review-panel__filters">
        <select v-model="statusFilter" @change="loadApps">
          <option value="">全部状态</option>
          <option value="pending_review">待审核</option>
          <option value="published">已上架</option>
          <option value="unpublished">已下架</option>
          <option value="rejected">已驳回</option>
        </select>
        <button type="button" class="ui-btn" @click="loadApps">刷新</button>
      </div>
    </header>

    <div v-if="errorMessage" class="review-alert review-alert--error">{{ errorMessage }}</div>
    <div v-if="issuedCreds" class="review-alert review-alert--creds" data-testid="admin-issued-sdk-creds">
      <div>
        <strong>已为「{{ issuedCreds.appName }}」签发 L2 SDK 凭证（client_secret 仅显示一次，请立即复制给接入方）</strong>
        <code class="mono">client_id={{ issuedCreds.client_id }}</code>
        <code class="mono">client_secret={{ issuedCreds.client_secret }}</code>
      </div>
      <button type="button" class="ui-btn" @click="issuedCreds = null">我已保存</button>
    </div>
    <table class="review-table">
      <thead>
        <tr>
          <th>应用 / 编码</th>
          <th>作者 / 部门</th>
          <th>分类 / 形态</th>
          <th>版本</th>
          <th>调度策略</th>
          <th>状态</th>
          <th>操作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-if="items.length === 0">
          <td colspan="7">当前筛选下暂无应用记录</td>
        </tr>
        <tr v-for="item in items" :key="item.id">
          <td>
            <strong>{{ item.name }}</strong>
            <small class="mono">{{ item.app_code }}</small>
          </td>
          <td>{{ item.owner_display_name || item.owner_username || '-' }} · {{ item.owner_department || '未设置' }}</td>
          <td>
            <div>{{ item.business_category }} · {{ item.runtime_kind }}</div>
            <small class="sdk-tag">{{ reviewSdkLabel(item) }}</small>
          </td>
          <td class="ui-tabular">
            线上 {{ item.published_version || '-' }} / 待审 {{ item.editing_version || '-' }}
          </td>
          <td>
            <select
              v-if="item.runtime_kind === 'win_exe' || item.runtime_kind === 'linux_bin'"
              class="placement-select"
              :value="item.placement_mode === 'pinned_node' && item.target_node_id ? String(item.target_node_id) : 'auto'"
              :data-testid="`admin-placement-${item.id}`"
              @change="handlePlacementChange(item, ($event.target as HTMLSelectElement).value)"
            >
              <option value="auto">自动五级调度</option>
              <option
                v-for="node in matchingNodesFor(item.runtime_kind)"
                :key="node.id"
                :value="String(node.id)"
              >
                钉选：{{ node.node_key }} ({{ node.host }})
              </option>
            </select>
            <span v-else class="mono">浏览器 / 外部</span>
          </td>
          <td>
            <UiStatusBadge
              :label="item.editing_review_status === 'pending_review' ? '待审核修订' : item.review_status"
              :tone="item.review_status === 'published' ? 'success' : item.editing_review_status === 'pending_review' ? 'warning' : 'neutral'"
            />
          </td>
          <td class="review-actions">
            <button
              v-if="item.editing_review_status === 'pending_review'"
              type="button"
              class="ui-btn ui-btn--primary"
              :data-testid="`admin-approve-${item.id}`"
              @click="handleApprove(item.id, true)"
            >
              通过并上架
            </button>
            <button
              v-if="item.editing_review_status === 'pending_review'"
              type="button"
              class="ui-btn"
              :data-testid="`admin-reject-${item.id}`"
              @click="handleReject(item.id)"
            >
              驳回
            </button>
            <button
              v-if="item.review_status === 'published'"
              type="button"
              class="ui-btn"
              :data-testid="`admin-force-unpublish-${item.id}`"
              @click="handleForceUnpublish(item.id)"
            >
              强制下架
            </button>
          </td>
        </tr>
      </tbody>
    </table>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'

import UiStatusBadge from '@/components/ui/UiStatusBadge.vue'
import { pushToast } from '@/composables/useToast'
import {
  approveAdminUserApp,
  forceUnpublishAdminUserApp,
  listAdminUserApps,
  listExecutionNodes,
  rejectAdminUserApp,
  updateAdminUserAppPlacement,
} from '@/modules/apps/services/api/userApps'
import type { ExecutionNodeRecord, UserAppRecord } from '@/modules/apps/types'

const statusFilter = ref('pending_review')
const items = ref<UserAppRecord[]>([])
const executionNodes = ref<ExecutionNodeRecord[]>([])
const errorMessage = ref('')
const issuedCreds = ref<{ appName: string; client_id: string; client_secret: string } | null>(null)

function matchingNodesFor(runtimeKind: string) {
  const os = runtimeKind === 'win_exe' ? 'windows' : 'linux'
  return executionNodes.value.filter((n) => n.os_type === os)
}

function reviewSdkLabel(item: UserAppRecord): string {
  if (item.business_category === 'compute_tool' || item.sdk_mode === 'disabled') return '纯 L1（强制）'
  if (item.sdk_status === 'l2_verified') return 'L2 已验证运行'
  if (item.sdk_detection_source === 'auto_inspect') return 'L2 自动检出（请核验内网/权限）'
  if (item.sdk_detection_source === 'credentials') return 'L2 已签发凭证待验'
  if (item.integration_tier === 'tier2_sdk' || item.sdk_mode === 'enabled') return 'L2 手动启用（请核验内网/权限）'
  return 'L1 轻量打开'
}

async function handlePlacementChange(item: UserAppRecord, value: string) {
  try {
    if (value === 'auto') {
      await updateAdminUserAppPlacement(item.id, { placement_mode: 'auto', target_node_id: null })
      pushToast({ title: `${item.name} 已切回自动五级选机`, tone: 'success' })
    } else {
      await updateAdminUserAppPlacement(item.id, { placement_mode: 'pinned_node', target_node_id: Number(value) })
      pushToast({ title: `${item.name} 已钉选到指定执行节点`, tone: 'success' })
    }
    await loadApps()
  } catch (error) {
    pushToast({ title: '更新调度策略失败', detail: error instanceof Error ? error.message : '请重试', tone: 'danger' })
  }
}

async function loadApps() {
  errorMessage.value = ''
  try {
    const [appsRes, nodesRes] = await Promise.all([
      listAdminUserApps(statusFilter.value || undefined),
      listExecutionNodes().catch(() => ({ data: { items: [] as ExecutionNodeRecord[] } })),
    ])
    items.value = appsRes.data.items || []
    executionNodes.value = nodesRes.data.items || []
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '加载审核队列失败'
  }
}

async function handleApprove(appId: number, publishImmediately: boolean) {
  try {
    const res = await approveAdminUserApp(appId, publishImmediately)
    if (res.data?.sdk_credentials?.client_id && res.data?.sdk_credentials?.client_secret) {
      issuedCreds.value = {
        appName: res.data.app?.name || `App #${appId}`,
        client_id: res.data.sdk_credentials.client_id,
        client_secret: res.data.sdk_credentials.client_secret,
      }
    }
    pushToast({ title: '已通过审核并更新线上版本', tone: 'success' })
    await loadApps()
  } catch (error) {
    pushToast({ title: '审批失败', detail: error instanceof Error ? error.message : '请重试', tone: 'danger' })
  }
}

async function handleReject(appId: number) {
  const reason = window.prompt('请输入驳回原因（必填）：', '请补充接口校验说明或修复包结构')
  if (!reason || !reason.trim()) return
  try {
    await rejectAdminUserApp(appId, reason.trim())
    pushToast({ title: '已驳回应用', tone: 'info' })
    await loadApps()
  } catch (error) {
    pushToast({ title: '驳回失败', detail: error instanceof Error ? error.message : '请重试', tone: 'danger' })
  }
}

async function handleForceUnpublish(appId: number) {
  const reason = window.prompt('请输入强制下架原因：', '存在安全或运行异常，暂停对外使用')
  if (!reason) return
  try {
    await forceUnpublishAdminUserApp(appId, reason.trim(), false)
    pushToast({ title: '已强制下架（作者需重新提审）', tone: 'warning' })
    await loadApps()
  } catch (error) {
    pushToast({ title: '强制下架失败', detail: error instanceof Error ? error.message : '请重试', tone: 'danger' })
  }
}

onMounted(() => {
  void loadApps()
})
</script>

<style scoped>
.review-panel {
  display: grid;
  gap: 14px;
}

.review-panel__head {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
}

.review-panel__head h2 {
  margin: 0;
  font-size: 17px;
}

.review-panel__head p {
  margin: 4px 0 0;
  font-size: 13px;
  color: var(--portal-muted);
}

.review-panel__filters {
  display: flex;
  gap: 8px;
}

.review-panel__filters select {
  min-height: 34px;
  padding: 0 10px;
  border: 1px solid var(--portal-border-strong);
  border-radius: var(--portal-radius-sm);
  background: var(--portal-surface);
}

.review-alert--error {
  padding: 10px 12px;
  border-radius: var(--portal-radius-sm);
  border: 1px solid var(--portal-danger-border);
  background: var(--portal-danger-surface);
  color: var(--portal-danger);
}

.review-alert--creds {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  padding: 12px 14px;
  border-radius: var(--portal-radius-sm);
  border: 1px solid var(--portal-success-border);
  background: var(--portal-success-surface);
  color: var(--portal-ink);
}

.review-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
}

.review-table th,
.review-table td {
  padding: 10px 12px;
  border-bottom: 1px solid var(--portal-border);
  text-align: left;
  vertical-align: top;
}

.review-table th {
  background: var(--portal-surface-subtle);
  color: var(--portal-muted);
}

.mono {
  display: block;
  font-family: Consolas, monospace;
  font-size: 11.5px;
  color: var(--portal-muted);
}

.sdk-tag {
  display: inline-block;
  margin-top: 2px;
  font-size: 11.5px;
  color: var(--portal-primary);
}

.review-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
</style>
