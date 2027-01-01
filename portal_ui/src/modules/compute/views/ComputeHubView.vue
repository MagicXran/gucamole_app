<template>
  <section class="compute-hub ui-surface">
    <header class="compute-hub__header">
      <div>
        <h1>仿真工作台</h1>
        <p>统一管理与启动商业 CAE/CAD 软件、自研仿真 APP 与计算工具，支持多标签并行计算。</p>
      </div>
      <div class="compute-hub__quick-actions">
        <button
          type="button"
          class="ui-btn"
          :class="{ 'compute-hub__copied': copiedUnc }"
          data-testid="commercial-copy-unc"
          @click="handleCopyUnc"
        >
          {{ copiedUnc ? '已复制路径' : '复制 \\\\tsclient\\UserSpace' }}
        </button>
        <button
          type="button"
          class="ui-btn ui-btn--primary"
          data-testid="commercial-open-guide"
          @click="openGuide(0)"
        >
          快速上手指南
        </button>
      </div>
    </header>

    <div class="compute-hub__kpi-strip ui-tabular" aria-label="仿真资源概览" data-testid="compute-kpi-strip">
      <div class="compute-kpi">
        <span class="compute-kpi__label">授权仿真应用</span>
        <strong class="compute-kpi__value">{{ computeStore.apps.length }}</strong>
      </div>
      <div class="compute-kpi">
        <span class="compute-kpi__label">立即可用</span>
        <strong class="compute-kpi__value compute-kpi__value--success">{{ readyAppsCount }}</strong>
      </div>
      <div class="compute-kpi">
        <span class="compute-kpi__label">我的运行中会话</span>
        <strong class="compute-kpi__value compute-kpi__value--primary">{{ mySessions.length }}</strong>
      </div>
      <div class="compute-kpi">
        <span class="compute-kpi__label">全站当前排队</span>
        <strong class="compute-kpi__value">{{ totalQueuedCount }}</strong>
      </div>
    </div>

    <section
      v-if="mySessions.length > 0"
      class="compute-hub__sessions"
      aria-label="当前运行中的会话"
      data-testid="compute-active-sessions"
    >
      <div class="compute-hub__sessions-head">
        <UiStatusBadge label="运行中会话" tone="success" />
        <span class="compute-hub__sessions-note">
          独立仿真应用已启用长时挂机保护，无需保持鼠标操作；计算彻底完成后请点击软件右上角 × 正常退出。
        </span>
      </div>
      <div class="compute-hub__session-chips">
        <span v-for="item in mySessions" :key="item.session_id" class="session-chip ui-tabular">
          <strong>{{ item.app_name }}</strong>
          <small>已运行 {{ formatDuration(item.duration_seconds) }}</small>
        </span>
      </div>
    </section>

    <div class="compute-hub__toolbar">
      <UiSegmentedTabs
        v-model="activeCategory"
        :items="categoryTabs"
        aria-label="应用分类筛选"
        test-id-prefix="compute-kind"
      />
      <div class="compute-hub__search">
        <AppFilterBar v-model="computeStore.query" />
      </div>
    </div>

    <div v-if="computeStore.errorMessage" class="compute-hub__state compute-hub__state--error">
      {{ computeStore.errorMessage }}
    </div>
    <div v-else-if="computeStore.loading" class="compute-hub__state">正在加载可用仿真资源...</div>
    <div v-else-if="visibleApps.length === 0" class="compute-hub__state">当前分类下暂无可用软件</div>
    <div v-else class="compute-hub__grid">
      <AppCard
        v-for="app in visibleApps"
        :key="app.capacity_pool_id ?? app.pool_id ?? app.runtime_id ?? app.id"
        :app="app"
        :show-pin="true"
        :pinned="pinnedIds.has(app.id)"
        @toggle-pin="togglePin"
      />
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import UiSegmentedTabs, { type TabItem } from '@/components/ui/UiSegmentedTabs.vue'
import UiStatusBadge from '@/components/ui/UiStatusBadge.vue'
import { pushToast } from '@/composables/useToast'
import AppCard from '@/modules/compute/components/AppCard.vue'
import AppFilterBar from '@/modules/compute/components/AppFilterBar.vue'
import { useComputeAutoRefresh } from '@/modules/compute/composables/useComputeAutoRefresh'
import { getMyActiveSessions, type MyActiveSessionItem } from '@/services/api/compute'
import { copyRemoteUserSpaceUnc, useOnboardingGuide } from '@/shell/useOnboardingGuide'
import { useComputeStore } from '@/stores/compute'

const route = useRoute()
const router = useRouter()
const computeStore = useComputeStore()
const { openGuide } = useOnboardingGuide()

const PINNED_STORAGE_KEY = 'nercar_portal_pinned_apps_v1'

function loadPinnedIds(): Set<number> {
  try {
    const raw = window.localStorage.getItem(PINNED_STORAGE_KEY)
    if (!raw) return new Set()
    const parsed = JSON.parse(raw)
    if (!Array.isArray(parsed)) return new Set()
    return new Set(parsed.map((id) => Number(id)).filter((id) => Number.isFinite(id) && id > 0))
  } catch {
    return new Set()
  }
}

const copiedUnc = ref(false)
const mySessions = ref<MyActiveSessionItem[]>([])
const pinnedIds = ref<Set<number>>(loadPinnedIds())
let copyTimer: ReturnType<typeof setTimeout> | null = null

function togglePin(appId: number) {
  const next = new Set(pinnedIds.value)
  const app = computeStore.apps.find((item) => item.id === appId)
  if (next.has(appId)) {
    next.delete(appId)
    pushToast({ title: `已取消置顶「${app?.name || `应用 #${appId}`}」`, tone: 'info', durationMs: 2600 })
  } else {
    next.add(appId)
    pushToast({ title: `已置顶收藏「${app?.name || `应用 #${appId}`}」`, tone: 'success', durationMs: 2600 })
  }
  pinnedIds.value = next
  try {
    window.localStorage.setItem(PINNED_STORAGE_KEY, JSON.stringify([...next]))
  } catch {
    // ignore storage errors
  }
}

const readyAppsCount = computed(() => computeStore.apps.filter((app) => app.has_capacity).length)
const totalQueuedCount = computed(() =>
  computeStore.apps.reduce((sum, app) => sum + Number(app.queued_count || 0), 0),
)

function resolveInitialCategory(): string {
  const queryKind = typeof route.query.kind === 'string' ? route.query.kind : ''
  if (queryKind === 'commercial_software' || queryKind === 'simulation_app' || queryKind === 'compute_tool') {
    return queryKind
  }
  return 'all'
}

const activeCategory = ref<string>(resolveInitialCategory())

const categoryTabs = computed<TabItem[]>(() => {
  const all = computeStore.filteredApps
  const pinnedCount = all.filter((app) => pinnedIds.value.has(app.id)).length
  const tabs: TabItem[] = [{ value: 'all', label: '全部应用', count: all.length }]
  if (pinnedCount > 0) {
    tabs.push({ value: 'pinned', label: '★ 常用收藏', count: pinnedCount })
  }
  tabs.push(
    {
      value: 'commercial_software',
      label: '商业软件',
      count: all.filter((app) => !app.app_kind || app.app_kind === 'commercial_software').length,
    },
    {
      value: 'simulation_app',
      label: '仿真 APP',
      count: all.filter((app) => app.app_kind === 'simulation_app').length,
    },
    {
      value: 'compute_tool',
      label: '计算工具',
      count: all.filter((app) => app.app_kind === 'compute_tool').length,
    },
  )
  return tabs
})

const visibleApps = computed(() => {
  const all = computeStore.filteredApps
  let filtered = all
  if (activeCategory.value === 'pinned') {
    filtered = all.filter((app) => pinnedIds.value.has(app.id))
  } else if (activeCategory.value === 'commercial_software') {
    filtered = all.filter((app) => !app.app_kind || app.app_kind === 'commercial_software')
  } else if (activeCategory.value !== 'all') {
    filtered = all.filter((app) => app.app_kind === activeCategory.value)
  }
  return [...filtered].sort((a, b) => Number(pinnedIds.value.has(b.id)) - Number(pinnedIds.value.has(a.id)))
})

watch(activeCategory, (nextKind) => {
  if (route.path !== '/compute') return
  const nextQuery = nextKind === 'all' ? {} : { kind: nextKind }
  void router.replace({ path: '/compute', query: nextQuery })
})

watch(
  () => route.query.kind,
  () => {
    activeCategory.value = resolveInitialCategory()
  },
)

function formatDuration(seconds: number) {
  if (!seconds || seconds < 60) return `${Math.max(0, seconds)}s`
  const h = Math.floor(seconds / 3600)
  const m = Math.floor((seconds % 3600) / 60)
  return h > 0 ? `${h}h ${m}m` : `${m}m`
}

async function handleCopyUnc() {
  const ok = await copyRemoteUserSpaceUnc()
  if (ok) {
    copiedUnc.value = true
    pushToast({
      title: '已复制共享盘路径',
      detail: '可在 Fluent / FreeCAD 等对话框地址栏直接粘贴 \\\\tsclient\\UserSpace',
      tone: 'success',
      durationMs: 3200,
    })
    if (copyTimer) clearTimeout(copyTimer)
    copyTimer = setTimeout(() => {
      copiedUnc.value = false
    }, 1800)
  }
}

async function loadMySessions() {
  try {
    const response = await getMyActiveSessions()
    mySessions.value = response.data.sessions || []
  } catch {
    mySessions.value = []
  }
}

useComputeAutoRefresh(computeStore)

onMounted(() => {
  void loadMySessions()
})

onBeforeUnmount(() => {
  if (copyTimer) clearTimeout(copyTimer)
})
</script>

<style scoped>
.compute-hub {
  display: grid;
  gap: 18px;
  padding: 22px 24px;
}

.compute-hub__header {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: flex-start;
  gap: 14px;
}

h1 {
  margin: 0;
  font-size: 24px;
  font-weight: 700;
  letter-spacing: -0.01em;
}

.compute-hub__header p {
  margin: 6px 0 0;
  font-size: 13.5px;
  color: var(--portal-muted);
}

.compute-hub__quick-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.compute-hub__copied {
  border-color: var(--portal-success-border);
  background: var(--portal-success-surface);
  color: var(--portal-success);
}

.compute-hub__kpi-strip {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
}

.compute-kpi {
  display: grid;
  gap: 3px;
  padding: 11px 14px;
  border-radius: var(--portal-radius-md);
  border: 1px solid var(--portal-border);
  background: var(--portal-surface-subtle);
}

.compute-kpi__label {
  font-size: 11.5px;
  color: var(--portal-muted);
}

.compute-kpi__value {
  font-size: 20px;
  font-weight: 800;
  line-height: 1.2;
  color: var(--portal-ink);
}

.compute-kpi__value--success {
  color: var(--portal-success);
}

.compute-kpi__value--primary {
  color: var(--portal-primary);
}

@container (max-width: 680px) {
  .compute-hub__kpi-strip {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

.compute-hub__sessions {
  display: grid;
  gap: 10px;
  padding: 12px 14px;
  border-radius: var(--portal-radius-md);
  border: 1px solid var(--portal-success-border);
  background: var(--portal-success-surface);
}

.compute-hub__sessions-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
}

.compute-hub__sessions-note {
  font-size: 12.5px;
  color: var(--portal-body);
}

.compute-hub__session-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.session-chip {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 5px 10px;
  border-radius: var(--portal-radius-sm);
  border: 1px solid var(--portal-success-border);
  background: var(--portal-surface);
  font-size: 12.5px;
}

.session-chip small {
  color: var(--portal-muted);
}

.compute-hub__toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.compute-hub__search {
  min-width: min(280px, 100%);
}

.compute-hub__grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(290px, 1fr));
  gap: 16px;
}

.compute-hub__state {
  padding: 28px;
  border-radius: var(--portal-radius-md);
  border: 1px dashed var(--portal-border-strong);
  background: var(--portal-surface-subtle);
  color: var(--portal-body);
  text-align: center;
  font-size: 14px;
}

.compute-hub__state--error {
  border-color: var(--portal-danger-border);
  background: var(--portal-danger-surface);
  color: var(--portal-danger);
}
</style>
