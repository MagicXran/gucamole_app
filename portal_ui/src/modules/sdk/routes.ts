import type { RouteRecordRaw } from 'vue-router'

export const sdkRoutes: RouteRecordRaw[] = [
  {
    path: '/sdk/platform',
    component: () => import('@/modules/sdk/views/PlatformSdkTimelineView.vue'),
  },
  {
    path: '/sdk/cloud',
    redirect: '/sdk/platform',
  },
  {
    path: '/sdk/simulation-app',
    component: () => import('@/modules/sdk/views/SimulationAppSdkView.vue'),
  },
]
