import type { RouteRecordRaw } from 'vue-router'

export const sdkRoutes: RouteRecordRaw[] = [
  {
    path: '/sdk/cloud',
    component: () => import('@/modules/sdk/views/CloudSdkView.vue'),
  },
  {
    path: '/sdk/simulation-app',
    component: () => import('@/modules/sdk/views/SimulationAppSdkView.vue'),
  },
]
