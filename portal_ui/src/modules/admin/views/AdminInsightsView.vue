<template>
  <section class="admin-hub ui-surface">
    <header class="admin-hub__header">
      <div>
        <h1>统计与审计</h1>
        <p>掌握软件与算例使用热度排行，按时间、用户与动作追溯平台全量操作审计流水。</p>
      </div>
    </header>

    <UiSegmentedTabs
      v-model="activeTab"
      :items="tabs"
      aria-label="统计与审计分页"
      test-id-prefix="admin-insights-tab"
    />

    <div class="admin-hub__body">
      <AdminAnalyticsView v-if="activeTab === 'analytics'" />
      <AdminAuditView v-else />
    </div>
  </section>
</template>

<script setup lang="ts">
import { ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import UiSegmentedTabs, { type TabItem } from '@/components/ui/UiSegmentedTabs.vue'
import AdminAnalyticsView from '@/modules/admin/views/AdminAnalyticsView.vue'
import AdminAuditView from '@/modules/admin/views/AdminAuditView.vue'

const route = useRoute()
const router = useRouter()

const tabs: TabItem[] = [
  { value: 'analytics', label: '使用统计看板' },
  { value: 'audit', label: '安全审计日志' },
]

function resolveTab(): string {
  return route.query.tab === 'audit' ? 'audit' : 'analytics'
}

const activeTab = ref(resolveTab())

watch(activeTab, (tab) => {
  if (route.path !== '/admin/insights') return
  void router.replace({ path: '/admin/insights', query: tab === 'analytics' ? {} : { tab } })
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
