import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory } from 'vue-router'

import ComputeHubView from '@/modules/compute/views/ComputeHubView.vue'
import { createPortalRouter } from '@/router'
import * as computeApi from '@/services/api/compute'
import { useSessionStore } from '@/stores/session'

describe('ComputeHubView', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })

  it('renders renamed 仿真资源 workbench, pins apps, and excludes simulation_app entries', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const sessionStore = useSessionStore()
    sessionStore.$patch({
      authenticated: true,
      user: { user_id: 2, username: 'eng', display_name: '工程师', is_admin: false },
    })

    vi.spyOn(computeApi, 'listRemoteApps').mockResolvedValue({
      data: [
        {
          id: 1,
          pool_id: 10,
          capacity_pool_id: 10,
          name: 'Fluent 2021 R1',
          icon: 'desktop',
          app_kind: 'commercial_software',
          protocol: 'rdp',
          active_count: 1,
          queued_count: 0,
          max_concurrent: 3,
          has_capacity: true,
        },
        {
          id: 2,
          pool_id: 11,
          capacity_pool_id: 11,
          name: '连铸凝固仿真APP',
          icon: 'desktop',
          app_kind: 'simulation_app',
          protocol: 'rdp',
          active_count: 0,
          queued_count: 0,
          max_concurrent: 2,
          has_capacity: true,
        },
        {
          id: 3,
          pool_id: 12,
          capacity_pool_id: 12,
          name: 'MeshTool',
          icon: 'desktop',
          app_kind: 'compute_tool',
          protocol: 'rdp',
          active_count: 0,
          queued_count: 0,
          max_concurrent: 2,
          has_capacity: true,
        },
      ],
      headers: {},
    } as never)

    vi.spyOn(computeApi, 'getMyActiveSessions').mockResolvedValue({
      data: {
        sessions: [
          {
            session_id: 'sess-1',
            app_id: 1,
            pool_id: 10,
            app_name: 'Fluent 2021 R1',
            started_at: '2027-01-01 09:00:00',
            last_heartbeat: '2027-01-01 10:00:00',
            status: 'active',
            duration_seconds: 3660,
          },
        ],
      },
      headers: {},
    } as never)

    const router = createPortalRouter(createMemoryHistory())
    await router.push('/compute')
    await router.isReady()

    const wrapper = mount(ComputeHubView, {
      global: { plugins: [pinia, router] },
    })
    await flushPromises()

    expect(wrapper.find('h1').text()).toBe('仿真资源')
    expect(wrapper.get('[data-testid="compute-active-sessions"]').text()).toContain('Fluent 2021 R1')
    expect(wrapper.get('[data-testid="compute-active-sessions"]').text()).toContain('1h 1m')
    expect(wrapper.text()).toContain('Fluent 2021 R1')
    expect(wrapper.text()).not.toContain('连铸凝固仿真APP')
    expect(wrapper.find('[data-testid="compute-kind-simulation_app"]').exists()).toBe(false)

    await wrapper.get('[data-testid="app-pin-1"]').trigger('click')
    expect(wrapper.find('[data-testid="compute-kind-pinned"]').exists()).toBe(true)
    await wrapper.get('[data-testid="compute-kind-pinned"]').trigger('click')
    expect(wrapper.text()).toContain('Fluent 2021 R1')
    expect(wrapper.text()).not.toContain('MeshTool')

    expect(wrapper.get('[data-testid="compute-kpi-strip"]').text()).toContain('2')
    await wrapper.get('[data-testid="compute-kind-compute_tool"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('.compute-hub__grid').text()).toContain('MeshTool')
    expect(wrapper.get('.compute-hub__grid').text()).not.toContain('Fluent 2021 R1')
  })
})
