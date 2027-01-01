import type { RouteRecordRaw } from 'vue-router'

export const adminRoutes: RouteRecordRaw[] = [
  {
    path: '/admin',
    component: () => import('@/modules/admin/views/AdminDashboardView.vue'),
    meta: { requiresAdmin: true },
  },
  {
    path: '/admin/resources',
    component: () => import('@/modules/admin/views/AdminResourcesView.vue'),
    meta: { requiresAdmin: true },
  },
  {
    path: '/admin/operations',
    component: () => import('@/modules/admin/views/AdminOperationsView.vue'),
    meta: { requiresAdmin: true },
  },
  {
    path: '/admin/access',
    component: () => import('@/modules/admin/views/AdminAccessView.vue'),
    meta: { requiresAdmin: true },
  },
  {
    path: '/admin/insights',
    component: () => import('@/modules/admin/views/AdminInsightsView.vue'),
    meta: { requiresAdmin: true },
  },
  {
    path: '/admin/pools',
    component: () => import('@/modules/admin/views/AdminPoolsView.vue'),
    meta: { requiresAdmin: true },
  },
  {
    path: '/admin/analytics',
    component: () => import('@/modules/admin/views/AdminAnalyticsView.vue'),
    meta: { requiresAdmin: true },
  },
  {
    path: '/admin/apps',
    component: () => import('@/modules/admin/views/AdminAppsView.vue'),
    meta: { requiresAdmin: true },
  },
  {
    path: '/admin/vscode-policies',
    component: () => import('@/modules/admin/views/AdminVscodePoliciesView.vue'),
    meta: { requiresAdmin: true },
  },
  {
    path: '/admin/users',
    component: () => import('@/modules/admin/views/AdminUsersView.vue'),
    meta: { requiresAdmin: true },
  },
  {
    path: '/admin/acl',
    component: () => import('@/modules/admin/views/AdminAclView.vue'),
    meta: { requiresAdmin: true },
  },
  {
    path: '/admin/queues',
    component: () => import('@/modules/admin/views/AdminQueuesView.vue'),
    meta: { requiresAdmin: true },
  },
  {
    path: '/admin/monitor',
    component: () => import('@/modules/admin/views/AdminMonitorView.vue'),
    meta: { requiresAdmin: true },
  },
  {
    path: '/admin/workers',
    component: () => import('@/modules/admin/views/AdminWorkersView.vue'),
    meta: { requiresAdmin: true },
  },
  {
    path: '/admin/audit',
    component: () => import('@/modules/admin/views/AdminAuditView.vue'),
    meta: { requiresAdmin: true },
  },
]
