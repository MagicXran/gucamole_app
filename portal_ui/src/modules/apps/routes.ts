import type { RouteRecordRaw } from 'vue-router'

export const appHubRoutes: RouteRecordRaw[] = [
  {
    path: '/apps',
    component: () => import('@/modules/apps/views/SimulationAppsHubView.vue'),
  },
  {
    path: '/apps/:appId/run',
    component: () => import('@/modules/apps/views/WebAppHostView.vue'),
  },
]
