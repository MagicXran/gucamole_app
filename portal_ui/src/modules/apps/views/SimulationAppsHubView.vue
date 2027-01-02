<template>
  <section class="apps-hub ui-surface" data-testid="simulation-apps-hub">
    <header class="apps-hub__header">
      <div>
        <h1>仿真 App</h1>
        <p>浏览、自主上传并运行纯前端 H5、第三方独立 B/S、Windows 可执行程序与 Linux 容器化仿真应用。</p>
      </div>
      <div class="apps-hub__search" v-if="activeTab === 'plaza'">
        <input
          v-model="keyword"
          type="search"
          placeholder="搜索应用名称或简介..."
          aria-label="搜索仿真 App"
        >
      </div>
    </header>

    <UiSegmentedTabs
      v-model="activeTab"
      :items="tabs"
      aria-label="仿真 App 分页"
      test-id-prefix="apps-hub-tab"
    />

    <div v-if="activeTab === 'plaza'" class="apps-hub__body">
      <div class="filter-row">
        <button
          v-for="cat in plazaCategories"
          :key="cat.value"
          type="button"
          class="filter-chip"
          :class="{ 'filter-chip--active': plazaCategory === cat.value }"
          @click="plazaCategory = cat.value"
        >
          {{ cat.label }}
        </button>
      </div>

      <div v-if="plazaLoading" class="apps-hub__state">应用广场加载中...</div>
      <div v-else-if="plazaApps.length === 0" class="apps-hub__state">
        暂无已上架的自研或第三方应用，可切换至「我的应用与上传」发布首个应用。
      </div>
      <div v-else class="apps-grid">
        <article v-for="item in plazaApps" :key="item.id" class="sim-app-card" :data-testid="`plaza-app-${item.id}`">
          <header class="sim-app-card__head">
            <div>
              <h2>{{ item.name }}</h2>
              <p>{{ runtimeLabel(item.runtime_kind) }} · v{{ item.published_version || '1.0.0' }}</p>
            </div>
            <UiStatusBadge
              :label="sdkBadgeLabel(item)"
              :tone="sdkBadgeTone(item)"
            />
          </header>
          <p class="sim-app-card__summary">{{ item.summary || '暂无简介' }}</p>
          <footer class="sim-app-card__foot">
            <span class="sim-app-card__owner">{{ item.owner_display_name || item.owner_username || '平台' }}</span>
            <button type="button" class="ui-btn ui-btn--primary" @click="openApp(item)">打开应用</button>
          </footer>
        </article>
      </div>
    </div>

    <div v-else class="apps-hub__body">
      <AppUploadCategoryCards @select="openUploadModal" />

      <section class="my-apps-section">
        <header class="my-apps-section__head">
          <h2>我的应用与版本状态</h2>
          <button type="button" class="ui-btn" @click="loadMyApps">刷新</button>
        </header>

        <div v-if="myLoading" class="apps-hub__state">加载中...</div>
        <table v-else class="my-apps-table">
          <thead>
            <tr>
              <th>名称 / 编码</th>
              <th>分类 / 形态</th>
              <th>线上版本</th>
              <th>状态 / 修订</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="myApps.length === 0">
              <td colspan="5">暂未上传任何应用，请点击上方三类卡片发起上传。</td>
            </tr>
            <tr v-for="item in myApps" :key="item.id">
              <td>
                <strong>{{ item.name }}</strong>
                <small class="mono">{{ item.app_code }}</small>
              </td>
              <td>{{ categoryLabel(item.business_category) }} · {{ runtimeLabel(item.runtime_kind) }}</td>
              <td class="ui-tabular">{{ item.published_version ? `v${item.published_version}` : '-' }}</td>
              <td>
                <UiStatusBadge :label="statusLabel(item)" :tone="statusTone(item)" />
                <small v-if="item.editing_reject_reason" class="reject-tip">驳回：{{ item.editing_reject_reason }}</small>
                <small v-if="item.unpublished_by === 'admin'" class="reject-tip">管理员强制下架：{{ item.unpublished_reason }}</small>
              </td>
              <td class="action-cell">
                <button
                  v-if="item.editing_review_status === 'draft' || item.editing_review_status === 'rejected'"
                  type="button"
                  class="ui-btn ui-btn--primary"
                  @click="runAction(() => submitUserAppReview(item.id), '已提交审核')"
                >
                  提交审核
                </button>
                <button
                  v-if="item.editing_review_status === 'pending_review'"
                  type="button"
                  class="ui-btn"
                  @click="runAction(() => withdrawUserAppReview(item.id), '已撤回审核')"
                >
                  撤回
                </button>
                <button
                  v-if="item.review_status === 'published'"
                  type="button"
                  class="ui-btn"
                  @click="runAction(() => authorUnpublishApp(item.id), '已下架')"
                >
                  下架
                </button>
                <button
                  v-if="item.review_status === 'unpublished' && item.unpublished_by === 'author'"
                  type="button"
                  class="ui-btn ui-btn--primary"
                  @click="runAction(() => authorRepublishApp(item.id), '已重新上架')"
                >
                  重新上架
                </button>
                <button
                  v-if="item.business_category !== 'compute_tool' && item.sdk_mode !== 'disabled'"
                  type="button"
                  class="ui-btn"
                  :data-testid="`app-credentials-btn-${item.id}`"
                  @click="openCredentials(item)"
                >
                  SDK 凭证
                </button>
              </td>
            </tr>
          </tbody>
        </table>

        <div v-if="credBanner" class="cred-banner" data-testid="app-credentials-banner">
          <div>
            <strong>{{ credBanner.appName }} · SDK 接入凭证</strong>
            <p class="mono">client_id: {{ credBanner.client_id || '尚未签发（点击右侧「立即签发」，签发后启动独立 Web 应用将自动携带 launch_code）' }}</p>
            <p v-if="credBanner.client_secret" class="mono">client_secret（仅展示一次）: {{ credBanner.client_secret }}</p>
          </div>
          <div class="cred-banner__actions">
            <button type="button" class="ui-btn ui-btn--primary" @click="rotateCredentials(credBanner.appId, credBanner.appName)">
              {{ credBanner.client_id ? '重置密钥' : '立即签发' }}
            </button>
            <button type="button" class="ui-btn" @click="credBanner = null">关闭</button>
          </div>
        </div>
      </section>
    </div>

    <AppUploadFormModal
      :open="modalOpen"
      :category="modalCategory"
      @close="modalOpen = false"
      @saved="handleSaved"
    />
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'

import UiSegmentedTabs, { type TabItem } from '@/components/ui/UiSegmentedTabs.vue'
import UiStatusBadge from '@/components/ui/UiStatusBadge.vue'
import { pushToast } from '@/composables/useToast'
import AppUploadCategoryCards from '@/modules/apps/components/AppUploadCategoryCards.vue'
import AppUploadFormModal from '@/modules/apps/components/AppUploadFormModal.vue'
import { renderGuacamoleWindow } from '@/modules/compute/services/launch'
import {
  authorRepublishApp,
  authorUnpublishApp,
  getUserAppCredentials,
  launchUserApp,
  listMyApps,
  listPlazaApps,
  rotateUserAppCredentials,
  submitUserAppReview,
  withdrawUserAppReview,
} from '@/modules/apps/services/api/userApps'
import type { BusinessCategory, UserAppRecord } from '@/modules/apps/types'

const router = useRouter()
const activeTab = ref('plaza')
const keyword = ref('')
const plazaCategory = ref('')
const plazaLoading = ref(false)
const myLoading = ref(false)
const plazaApps = ref<UserAppRecord[]>([])
const myApps = ref<UserAppRecord[]>([])

const modalOpen = ref(false)
const modalCategory = ref<BusinessCategory>('simulation_app')
const credBanner = ref<{ appId: number; appName: string; client_id: string | null; client_secret?: string } | null>(null)

const tabs = computed<TabItem[]>(() => [
  { value: 'plaza', label: '应用广场', count: plazaApps.value.length },
  { value: 'manage', label: '我的应用与上传', count: myApps.value.length },
])

const plazaCategories = [
  { value: '', label: '全部' },
  { value: 'simulation_app', label: '仿真 App' },
  { value: 'compute_tool', label: '仿真计算工具' },
]

function categoryLabel(cat: string) {
  if (cat === 'simulation_resource') return '仿真资源'
  if (cat === 'compute_tool') return '计算工具'
  return '仿真 App'
}

function runtimeLabel(kind: string) {
  const map: Record<string, string> = {
    static_h5: '纯前端 H5',
    external_web: '独立 B/S',
    win_exe: 'Windows EXE',
    linux_bin: 'Linux 程序',
    remote_instance: '远程节点实例',
  }
  return map[kind] || kind
}

function statusLabel(item: UserAppRecord) {
  if (item.editing_review_status === 'pending_review') return '修订待审核'
  const map: Record<string, string> = {
    draft: '草稿',
    pending_review: '待审核',
    rejected: '已驳回',
    approved: '待上架',
    published: '已上架',
    unpublished: '已下架',
    archived: '已归档',
  }
  return map[item.review_status] || item.review_status
}

function statusTone(item: UserAppRecord): 'success' | 'warning' | 'danger' | 'info' | 'neutral' {
  if (item.editing_review_status === 'pending_review' || item.review_status === 'pending_review') return 'warning'
  if (item.review_status === 'published') return 'success'
  if (item.review_status === 'rejected' || item.unpublished_by === 'admin') return 'danger'
  return 'neutral'
}

async function loadPlaza() {
  plazaLoading.value = true
  try {
    const res = await listPlazaApps({
      business_category: plazaCategory.value || undefined,
      keyword: keyword.value.trim() || undefined,
    })
    plazaApps.value = res.data.items || []
  } catch {
    plazaApps.value = []
  } finally {
    plazaLoading.value = false
  }
}

async function loadMyApps() {
  myLoading.value = true
  try {
    const res = await listMyApps()
    myApps.value = res.data.items || []
  } catch {
    myApps.value = []
  } finally {
    myLoading.value = false
  }
}

function openUploadModal(category: BusinessCategory) {
  modalCategory.value = category
  modalOpen.value = true
}

function sdkBadgeLabel(item: UserAppRecord): string {
  if (item.sdk_status === 'l2_verified') return 'L2 SDK'
  if (item.integration_tier === 'tier2_sdk' || item.sdk_status === 'l2_detected') return 'L2 待验'
  return 'L1 打开'
}

function sdkBadgeTone(item: UserAppRecord): 'info' | 'neutral' | 'success' {
  if (item.sdk_status === 'l2_verified') return 'success'
  if (item.integration_tier === 'tier2_sdk' || item.sdk_status === 'l2_detected') return 'info'
  return 'neutral'
}

async function openApp(item: UserAppRecord) {
  if (item.runtime_kind === 'static_h5' || item.runtime_kind === 'external_web') {
    void router.push(`/apps/${item.id}/run`)
    return
  }
  if (item.runtime_kind === 'win_exe' || item.runtime_kind === 'linux_bin') {
    const popup = window.open('', '_blank')
    try {
      const res = await launchUserApp(item.id)
      if (res.data.redirect_url) {
        if (popup) {
          renderGuacamoleWindow(popup, item.name, res.data.redirect_url)
        } else {
          const retryPopup = window.open('', '_blank')
          if (!retryPopup) {
            throw new Error('弹窗被浏览器拦截，请允许本站弹出窗口')
          }
          renderGuacamoleWindow(retryPopup, item.name, res.data.redirect_url)
        }
      } else if (popup) {
        popup.close()
      }
      const nodeTip = res.data.schedule_reason || res.data.node_name || res.data.rds_host || ''
      pushToast({
        title: `已发起 ${item.name} 远程启动`,
        detail: res.data.task_id
          ? `任务 ${res.data.task_id} 已调度（${nodeTip}），可在任务监控页实时查看日志与产物。`
          : `已调度运行：${nodeTip}`,
        tone: 'success',
      })
      if (item.integration_tier === 'tier2_sdk' || res.data.ui_mode === 'headless_batch') {
        void router.push(`/apps/${item.id}/run`)
      }
    } catch (error) {
      if (popup) popup.close()
      const detail =
        (error as { response?: { data?: { detail?: { message?: string } | string } } })?.response?.data?.detail
      const msg =
        typeof detail === 'string'
          ? detail
          : detail?.message || (error instanceof Error ? error.message : '请确认对应执行节点已就绪')
      pushToast({
        title: `启动 ${item.name} 失败`,
        detail: msg,
        tone: 'danger',
      })
    }
    return
  }
  pushToast({
    title: `正在准备 ${item.name}`,
    detail: '该运行形态需配置对应执行节点后启动。',
    tone: 'info',
  })
}

async function openCredentials(item: UserAppRecord) {
  try {
    const res = await getUserAppCredentials(item.id)
    credBanner.value = {
      appId: item.id,
      appName: item.name,
      client_id: res.data.client_id,
    }
  } catch (error) {
    pushToast({
      title: '读取 SDK 凭证失败',
      detail: error instanceof Error ? error.message : '请稍后重试',
      tone: 'danger',
    })
  }
}

async function rotateCredentials(appId: number, appName: string) {
  try {
    const res = await rotateUserAppCredentials(appId)
    credBanner.value = {
      appId,
      appName,
      client_id: res.data.client_id,
      client_secret: res.data.client_secret,
    }
    pushToast({ title: '已签发新的 L2 SDK 凭证，请及时保存密钥', tone: 'success' })
  } catch (error) {
    pushToast({
      title: '重置 SDK 凭证失败',
      detail: error instanceof Error ? error.message : '请稍后重试',
      tone: 'danger',
    })
  }
}

async function runAction(action: () => Promise<unknown>, okMsg: string) {
  try {
    await action()
    pushToast({ title: okMsg, tone: 'success' })
    await Promise.all([loadMyApps(), loadPlaza()])
  } catch (error) {
    pushToast({
      title: '操作失败',
      detail: error instanceof Error ? error.message : '请稍后重试',
      tone: 'danger',
    })
  }
}

async function handleSaved({ autoPublished }: { autoPublished?: boolean }) {
  pushToast({
    title: autoPublished ? '已按免审策略直接上架' : '保存成功',
    tone: 'success',
  })
  await Promise.all([loadMyApps(), loadPlaza()])
}

watch([plazaCategory, keyword], () => {
  void loadPlaza()
})

onMounted(() => {
  void Promise.all([loadPlaza(), loadMyApps()])
})
</script>

<style scoped>
.apps-hub {
  display: grid;
  gap: 18px;
  padding: 22px 24px;
}

.apps-hub__header {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
}

.apps-hub__header h1 {
  margin: 0;
  font-size: 24px;
  font-weight: 700;
}

.apps-hub__header p {
  margin: 6px 0 0;
  font-size: 13.5px;
  color: var(--portal-muted);
}

.apps-hub__search input {
  min-width: 240px;
  min-height: 36px;
  padding: 0 12px;
  border: 1px solid var(--portal-border-strong);
  border-radius: var(--portal-radius-sm);
  background: var(--portal-surface);
  color: var(--portal-ink);
}

.apps-hub__body {
  display: grid;
  gap: 18px;
}

.filter-row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.filter-chip {
  padding: 6px 12px;
  border: 1px solid var(--portal-border);
  border-radius: 999px;
  background: var(--portal-surface);
  color: var(--portal-body);
  font-size: 12.5px;
  cursor: pointer;
}

.filter-chip--active {
  border-color: var(--portal-primary-border);
  background: var(--portal-primary-soft);
  color: var(--portal-primary);
  font-weight: 600;
}

.apps-hub__state {
  padding: 28px;
  border: 1px dashed var(--portal-border-strong);
  border-radius: var(--portal-radius-md);
  color: var(--portal-muted);
  text-align: center;
  font-size: 13.5px;
}

.apps-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(280px, 1fr));
  gap: 14px;
}

.sim-app-card {
  display: grid;
  gap: 12px;
  padding: 18px;
  border: 1px solid var(--portal-border);
  border-top: 3px solid #0e7490;
  border-radius: var(--portal-radius-lg);
  background: var(--portal-surface);
}

.sim-app-card__head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 10px;
}

.sim-app-card h2 {
  margin: 0;
  font-size: 16px;
}

.sim-app-card__head p {
  margin: 3px 0 0;
  font-size: 12px;
  color: var(--portal-muted);
}

.sim-app-card__summary {
  margin: 0;
  font-size: 13px;
  line-height: 1.5;
  color: var(--portal-body);
}

.sim-app-card__foot {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.sim-app-card__owner {
  font-size: 12px;
  color: var(--portal-muted);
}

.my-apps-section {
  display: grid;
  gap: 10px;
}

.my-apps-section__head {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.my-apps-section__head h2 {
  margin: 0;
  font-size: 16px;
}

.my-apps-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
}

.my-apps-table th,
.my-apps-table td {
  padding: 10px 12px;
  border-bottom: 1px solid var(--portal-border);
  text-align: left;
  vertical-align: top;
}

.my-apps-table th {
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

.reject-tip {
  display: block;
  margin-top: 4px;
  font-size: 11.5px;
  color: var(--portal-danger);
}

.action-cell {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.cred-banner {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  padding: 12px 14px;
  border: 1px solid var(--portal-primary-border);
  border-radius: var(--portal-radius-md);
  background: var(--portal-surface-subtle);
}

.cred-banner p {
  margin: 4px 0 0;
}

.cred-banner__actions {
  display: flex;
  gap: 8px;
}
</style>
