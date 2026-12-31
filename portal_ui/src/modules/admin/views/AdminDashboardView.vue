<template>
  <section class="admin-dashboard ui-surface">
    <header class="admin-dashboard__header">
      <div>
        <h1>系统管理工作台</h1>
        <p>集中管理仿真软件资源池、实时会话与调度、用户访问授权以及平台运行审计。</p>
      </div>
    </header>

    <div class="admin-dashboard__grid">
      <RouterLink
        v-for="item in adminItems"
        :key="item.key"
        :to="item.path || '/admin'"
        class="admin-dashboard__card"
      >
        <h2>{{ item.title }}</h2>
        <p>{{ adminSummary(item.path) }}</p>
      </RouterLink>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { RouterLink } from 'vue-router'

import { useNavigationStore } from '@/stores/navigation'

const navigationStore = useNavigationStore()
const adminItems = computed(() => {
  return navigationStore.menuTree.find((group) => group.key === 'admin')?.children || []
})

function adminSummary(path?: string) {
  if (path === '/admin/resources') {
    return '容量池并发配置、长时仿真窗口保持策略与 RemoteApp 运行实例维护。'
  }
  if (path === '/admin/operations') {
    return '在线仿真会话实时监控与回收、排队调度及可选脚本 Worker 状态。'
  }
  if (path === '/admin/access') {
    return '用户账号、个人空间配额与按用户/按软件双向访问授权管理。'
  }
  if (path === '/admin/insights') {
    return '软件与算例使用热度排行及全量安全操作审计日志检索。'
  }
  if (path === '/admin/pools') {
    return '容量池容量、自动放行、共享附件和回收策略。'
  }
  if (path === '/admin/analytics') {
    return '软件热度、案例活跃度、用户与部门排行。'
  }
  if (path === '/admin/apps') {
    return '运行实例配置、脚本绑定、健康状态和容量池归属。'
  }
  if (path === '/admin/users') {
    return '账号、改密、配额、管理员权限。'
  }
  if (path === '/admin/acl') {
    return '按用户和应用分配访问权限。'
  }
  if (path === '/admin/queues') {
    return '排队明细、状态查看、取消排队。'
  }
  if (path === '/admin/monitor') {
    return '会话活跃度、资源占用、实时态势。'
  }
  if (path === '/admin/workers') {
    return '节点组、节点状态、执行侧健康度。'
  }
  if (path === '/admin/audit') {
    return '按用户、动作、日期检索操作痕迹。'
  }
  return '系统管理入口。'
}
</script>

<style scoped>
.admin-dashboard {
  display: grid;
  gap: 18px;
  padding: 22px 24px;
}

.admin-dashboard__header h1 {
  margin: 0;
  font-size: 22px;
  font-weight: 700;
}

.admin-dashboard__header p {
  margin: 6px 0 0;
  font-size: 13.5px;
  color: var(--portal-muted);
}

.admin-dashboard__grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(240px, 1fr));
  gap: 14px;
}

.admin-dashboard__card {
  display: grid;
  gap: 6px;
  padding: 18px;
  border: 1px solid var(--portal-border);
  border-radius: var(--portal-radius-lg);
  text-decoration: none;
  color: var(--portal-ink);
  background: var(--portal-surface-subtle);
  transition: border-color 0.16s ease, box-shadow 0.16s ease, background-color 0.16s ease;
}

.admin-dashboard__card:hover {
  border-color: var(--portal-primary-border);
  background: var(--portal-surface);
  box-shadow: var(--portal-shadow-soft);
}

.admin-dashboard__card h2 {
  margin: 0;
  font-size: 16px;
  font-weight: 700;
}

.admin-dashboard__card p {
  margin: 0;
  font-size: 13px;
  color: var(--portal-body);
  line-height: 1.55;
}
</style>
