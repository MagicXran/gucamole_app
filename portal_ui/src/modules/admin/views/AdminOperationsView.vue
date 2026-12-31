<template>
  <section class="admin-hub ui-surface">
    <header class="admin-hub__header">
      <div>
        <h1>会话与调度</h1>
        <p>实时查看在线仿真会话、排队队列状态及可选脚本 Worker 节点健康度。</p>
      </div>
    </header>

    <UiSegmentedTabs
      v-model="activeTab"
      :items="tabs"
      aria-label="会话与调度分页"
      test-id-prefix="admin-operations-tab"
    />

    <div class="admin-hub__body">
      <AdminMonitorView v-if="activeTab === 'monitor'" />
      <AdminQueuesView v-else-if="activeTab === 'queues'" />
      <AdminWorkersView v-else />
    </div>
  </section>
</template>

<script setup lang="ts">
import { ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import UiSegmentedTabs, { type TabItem } from '@/components/ui/UiSegmentedTabs.vue'
import AdminMonitorView from '@/modules/admin/views/AdminMonitorView.vue'
import AdminQueuesView from '@/modules/admin/views/AdminQueuesView.vue'
import AdminWorkersView from '@/modules/admin/views/AdminWorkersView.vue'

const route = useRoute()
const router = useRouter()

const tabs: TabItem[] = [
  { value: 'monitor', label: '在线会话监控' },
  { value: 'queues', label: '排队与调度' },
  { value: 'workers', label: 'Worker 节点（可选）' },
]

function resolveTab(): string {
  const raw = typeof route.query.tab === 'string' ? route.query.tab : ''
  if (raw === 'queues' || raw === 'workers') return raw
  return 'monitor'
}

const activeTab = ref(resolveTab())

watch(activeTab, (tab) => {
  if (route.path !== '/admin/operations') return
  void router.replace({ path: '/admin/operations', query: tab === 'monitor' ? {} : { tab } })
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
