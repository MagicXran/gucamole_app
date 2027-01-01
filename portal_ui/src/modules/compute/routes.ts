import type { RouteRecordRaw } from 'vue-router'

import AppDetailView from './views/AppDetailView.vue'
import CommercialSoftwareView from './views/CommercialSoftwareView.vue'
import ComputeHubView from './views/ComputeHubView.vue'
import ComputeToolsView from './views/ComputeToolsView.vue'

export const computeRoutes: RouteRecordRaw[] = [
  {
    path: '/compute',
    component: ComputeHubView,
  },
  {
    path: '/compute/commercial',
    component: CommercialSoftwareView,
  },
  {
    path: '/compute/simulation',
    redirect: '/apps',
  },
  {
    path: '/compute/tools',
    component: ComputeToolsView,
  },
  {
    path: '/compute/pools/:poolId',
    component: AppDetailView,
  },
]
