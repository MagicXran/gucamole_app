<template>
  <section class="admin-hub ui-surface">
    <header class="admin-hub__header">
      <div>
        <h1>应用与资源池</h1>
        <p>统一管理容量池、独立应用窗口保持策略及 RemoteApp 运行实例配置。</p>
      </div>
    </header>

    <UiSegmentedTabs
      v-model="activeTab"
      :items="tabs"
      aria-label="应用与资源池分页"
      test-id-prefix="admin-resources-tab"
    />

    <div class="admin-hub__body">
      <AdminPoolsView v-if="activeTab === 'pools'" />
      <AdminAppsView v-else-if="activeTab === 'apps'" />
      <AdminExecutionNodesPanel v-else-if="activeTab === 'execution-nodes'" />
      <AdminUserAppReviewPanel v-else-if="activeTab === 'app-review'" />
      <AdminUserAppPolicyCard v-else-if="activeTab === 'app-policies'" />
      <AdminPlatformTimelinePanel v-else />
    </div>
  </section>
</template>

<script setup lang="ts">
import { defineAsyncComponent, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import UiSegmentedTabs, { type TabItem } from '@/components/ui/UiSegmentedTabs.vue'
import AdminAppsView from '@/modules/admin/views/AdminAppsView.vue'
import AdminPoolsView from '@/modules/admin/views/AdminPoolsView.vue'

const AdminExecutionNodesPanel = defineAsyncComponent(
  () => import('@/modules/admin/components/AdminExecutionNodesPanel.vue'),
)
const AdminUserAppReviewPanel = defineAsyncComponent(
  () => import('@/modules/admin/components/AdminUserAppReviewPanel.vue'),
)
const AdminUserAppPolicyCard = defineAsyncComponent(
  () => import('@/modules/admin/components/AdminUserAppPolicyCard.vue'),
)
const AdminPlatformTimelinePanel = defineAsyncComponent(
  () => import('@/modules/admin/components/AdminPlatformTimelinePanel.vue'),
)

const route = useRoute()
const router = useRouter()

const tabs: TabItem[] = [
  { value: 'pools', label: '容量池与保活策略' },
  { value: 'apps', label: '运行实例管理' },
  { value: 'execution-nodes', label: '异构执行节点' },
  { value: 'app-review', label: '自研 App 审核' },
  { value: 'app-policies', label: '自研 App 管控策略' },
  { value: 'platform-sdk', label: '平台版本与 SDK 发布' },
]

function resolveTab(): string {
  if (route.query.tab === 'apps') return 'apps'
  if (route.query.tab === 'execution-nodes') return 'execution-nodes'
  if (route.query.tab === 'app-review') return 'app-review'
  if (route.query.tab === 'app-policies') return 'app-policies'
  if (route.query.tab === 'platform-sdk') return 'platform-sdk'
  return 'pools'
}

const activeTab = ref(resolveTab())

watch(activeTab, (tab) => {
  if (route.path !== '/admin/resources') return
  void router.replace({ path: '/admin/resources', query: tab === 'pools' ? {} : { tab } })
})

watch(
  () => route.query.tab,
  () => {
    activeTab.value = resolveTab()
  },
)
</script>

<style scoped>
.admin-hub {
  display: grid;
  gap: 16px;
  padding: 22px 24px;
}

.admin-hub__header h1 {
  margin: 0;
  font-size: 22px;
  font-weight: 700;
}

.admin-hub__header p {
  margin: 5px 0 0;
  font-size: 13px;
  color: var(--portal-muted);
}

.admin-hub__body :deep(> section) {
  padding: 0;
  border: none;
  box-shadow: none;
  background: transparent;
}
</style>
