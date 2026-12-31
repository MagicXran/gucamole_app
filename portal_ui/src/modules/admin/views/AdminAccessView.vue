<template>
  <section class="admin-hub ui-surface">
    <header class="admin-hub__header">
      <div>
        <h1>用户与授权</h1>
        <p>统一维护平台账号配额、启停状态，并支持按用户或按软件双向批量授权。</p>
      </div>
    </header>

    <UiSegmentedTabs
      v-model="activeTab"
      :items="tabs"
      aria-label="用户与授权分页"
      test-id-prefix="admin-access-tab"
    />

    <div class="admin-hub__body">
      <AdminUsersView v-if="activeTab === 'users'" />
      <AdminAclView v-else />
    </div>
  </section>
</template>

<script setup lang="ts">
import { ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import UiSegmentedTabs, { type TabItem } from '@/components/ui/UiSegmentedTabs.vue'
import AdminAclView from '@/modules/admin/views/AdminAclView.vue'
import AdminUsersView from '@/modules/admin/views/AdminUsersView.vue'

const route = useRoute()
const router = useRouter()

const tabs: TabItem[] = [
  { value: 'users', label: '账号与配额' },
  { value: 'acl', label: '应用访问授权' },
]

function resolveTab(): string {
  return route.query.tab === 'acl' ? 'acl' : 'users'
}

const activeTab = ref(resolveTab())

watch(activeTab, (tab) => {
  if (route.path !== '/admin/access') return
  void router.replace({ path: '/admin/access', query: tab === 'users' ? {} : { tab } })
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
