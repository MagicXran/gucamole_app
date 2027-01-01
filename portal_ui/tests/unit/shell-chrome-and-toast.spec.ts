import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory } from 'vue-router'

import UiToastRegion from '@/components/ui/UiToastRegion.vue'
import { clearAllToasts, pushToast } from '@/composables/useToast'
import { createPortalRouter } from '@/router'
import QuickCommandPalette from '@/shell/QuickCommandPalette.vue'
import { closeCommandPalette, openCommandPalette } from '@/shell/useShellChrome'
import { useComputeStore } from '@/stores/compute'
import { useSessionStore } from '@/stores/session'

describe('UiToastRegion and QuickCommandPalette', () => {
  beforeEach(() => {
    clearAllToasts()
    closeCommandPalette()
    vi.restoreAllMocks()
  })

  it('renders toast stack and allows manual dismissal', async () => {
    const wrapper = mount(UiToastRegion)
    pushToast({ title: '已复制路径', detail: '\\\\tsclient\\UserSpace', tone: 'success', durationMs: 0 })
    await flushPromises()

    expect(wrapper.get('[data-testid="ui-toast-success"]').text()).toContain('已复制路径')
    await wrapper.get('.ui-toast__close').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="ui-toast-success"]').exists()).toBe(false)
  })

  it('filters authorized apps/routes and blocks IME composing Enter in QuickCommandPalette', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const sessionStore = useSessionStore()
    sessionStore.$patch({
      authenticated: true,
      user: { user_id: 2, username: 'eng', display_name: '工程师', is_admin: false },
      menuTree: [
        {
          key: 'workbench',
          title: '仿真工作台',
          children: [
            { key: 'compute_hub', title: '仿真工作台', path: '/compute' },
            { key: 'my_bookings', title: '资源预约', path: '/my/bookings' },
          ],
        },
      ],
    })

    const computeStore = useComputeStore()
    computeStore.$patch({
      loaded: true,
      apps: [
        {
          id: 7,
          pool_id: 7,
          capacity_pool_id: 7,
          name: 'Fluent 2021 R1',
          icon: 'desktop',
          app_kind: 'commercial_software',
          protocol: 'rdp',
          active_count: 1,
          queued_count: 0,
          max_concurrent: 3,
          has_capacity: true,
        },
      ],
    })

    const router = createPortalRouter(createMemoryHistory())
    await router.push('/compute')
    await router.isReady()

    const wrapper = mount(QuickCommandPalette, {
      global: { plugins: [pinia, router] },
    })

    openCommandPalette()
    await flushPromises()

    const input = wrapper.get('[data-testid="command-palette-input"]')
    await input.setValue('预约')
    await flushPromises()
    expect(wrapper.text()).toContain('资源预约')
    expect(wrapper.text()).not.toContain('管理总览')

    // IME composing Enter must NOT execute navigation
    await input.trigger('keydown', { key: 'Enter', isComposing: true })
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/compute')

    // Confirmed Enter navigates to /my/bookings
    await input.trigger('keydown', { key: 'Enter', isComposing: false })
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/my/bookings')
  })
})
