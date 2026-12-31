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
      />
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import UiSegmentedTabs, { type TabItem } from '@/components/ui/UiSegmentedTabs.vue'
import UiStatusBadge from '@/components/ui/UiStatusBadge.vue'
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

const copiedUnc = ref(false)
const mySessions = ref<MyActiveSessionItem[]>([])
let copyTimer: ReturnType<typeof setTimeout> | null = null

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
  return [
    { value: 'all', label: '全部应用', count: all.length },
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
  ]
})

const visibleApps = computed(() => {
  const all = computeStore.filteredApps
  if (activeCategory.value === 'all') return all
  if (activeCategory.value === 'commercial_software') {
    return all.filter((app) => !app.app_kind || app.app_kind === 'commercial_software')
  }
  return all.filter((app) => app.app_kind === activeCategory.value)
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
