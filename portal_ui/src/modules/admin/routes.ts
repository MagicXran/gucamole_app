import type { RouteRecordRaw } from 'vue-router'

import AdminAccessView from '@/modules/admin/views/AdminAccessView.vue'
import AdminAclView from '@/modules/admin/views/AdminAclView.vue'
import AdminAnalyticsView from '@/modules/admin/views/AdminAnalyticsView.vue'
import AdminAuditView from '@/modules/admin/views/AdminAuditView.vue'
import AdminAppsView from '@/modules/admin/views/AdminAppsView.vue'
import AdminDashboardView from '@/modules/admin/views/AdminDashboardView.vue'
import AdminInsightsView from '@/modules/admin/views/AdminInsightsView.vue'
import AdminMonitorView from '@/modules/admin/views/AdminMonitorView.vue'
import AdminOperationsView from '@/modules/admin/views/AdminOperationsView.vue'
import AdminPoolsView from '@/modules/admin/views/AdminPoolsView.vue'
import AdminQueuesView from '@/modules/admin/views/AdminQueuesView.vue'
import AdminResourcesView from '@/modules/admin/views/AdminResourcesView.vue'
import AdminUsersView from '@/modules/admin/views/AdminUsersView.vue'
import AdminVscodePoliciesView from '@/modules/admin/views/AdminVscodePoliciesView.vue'
import AdminWorkersView from '@/modules/admin/views/AdminWorkersView.vue'

export const adminRoutes: RouteRecordRaw[] = [
  {
    path: '/admin',
    component: AdminDashboardView,
    meta: {
      requiresAdmin: true,
    },
  },
  {
    path: '/admin/resources',
    component: AdminResourcesView,
    meta: {
      requiresAdmin: true,
    },
  },
  {
    path: '/admin/operations',
    component: AdminOperationsView,
    meta: {
      requiresAdmin: true,
    },
  },
  {
    path: '/admin/access',
    component: AdminAccessView,
    meta: {
      requiresAdmin: true,
    },
  },
  {
    path: '/admin/insights',
    component: AdminInsightsView,
    meta: {
      requiresAdmin: true,
    },
  },
  {
    path: '/admin/pools',
    component: AdminPoolsView,
    meta: {
      requiresAdmin: true,
    },
  },
  {
    path: '/admin/analytics',
    component: AdminAnalyticsView,
    meta: {
      requiresAdmin: true,
    },
  },
  {
    path: '/admin/apps',
    component: AdminAppsView,
    meta: {
      requiresAdmin: true,
    },
  },
  {
    path: '/admin/vscode-policies',
    component: AdminVscodePoliciesView,
    meta: {
      requiresAdmin: true,
    },
  },
  {
    path: '/admin/users',
    component: AdminUsersView,
    meta: {
      requiresAdmin: true,
    },
  },
  {
    path: '/admin/acl',
    component: AdminAclView,
    meta: {
      requiresAdmin: true,
    },
  },
  {
    path: '/admin/queues',
    component: AdminQueuesView,
    meta: {
      requiresAdmin: true,
    },
  },
  {
    path: '/admin/monitor',
    component: AdminMonitorView,
    meta: {
      requiresAdmin: true,
    },
  },
  {
    path: '/admin/workers',
    component: AdminWorkersView,
    meta: {
      requiresAdmin: true,
    },
  },
  {
    path: '/admin/audit',
    component: AdminAuditView,
    meta: {
      requiresAdmin: true,
    },
  },
]
