import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory } from 'vue-router'

import AdminAccessView from '@/modules/admin/views/AdminAccessView.vue'
import AdminInsightsView from '@/modules/admin/views/AdminInsightsView.vue'
import AdminOperationsView from '@/modules/admin/views/AdminOperationsView.vue'
import AdminResourcesView from '@/modules/admin/views/AdminResourcesView.vue'
import * as accessApi from '@/modules/admin/services/api/access'
import * as appsApi from '@/modules/admin/services/api/apps'
import { createPortalRouter } from '@/router'
import { useSessionStore } from '@/stores/session'

describe('Consolidated 4 Admin Workbenches', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })

  it('registers all 4 consolidated admin routes with admin guard', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const sessionStore = useSessionStore()
    sessionStore.$patch({
      authenticated: true,
      user: { user_id: 1, username: 'admin', display_name: '管理员', is_admin: true },
      menuTree: [
        {
          key: 'workbench',
          title: '工作台',
          children: [{ key: 'compute-hub', title: '仿真工作台', path: '/compute' }],
        },
        {
          key: 'admin',
          title: '系统管理',
          children: [
            { key: 'admin-resources', title: '应用与资源池', path: '/admin/resources' },
            { key: 'admin-operations', title: '会话与调度', path: '/admin/operations' },
            { key: 'admin-access', title: '用户与授权', path: '/admin/access' },
            { key: 'admin-insights', title: '统计与审计', path: '/admin/insights' },
          ],
        },
      ],
    })

    const router = createPortalRouter(createMemoryHistory())
    for (const path of ['/admin/resources', '/admin/operations', '/admin/access', '/admin/insights']) {
      await router.push(path)
      await router.isReady()
      expect(router.currentRoute.value.path).toBe(path)
      expect(router.currentRoute.value.matched.some((r) => r.meta.requiresAdmin)).toBe(true)
    }

    expect(AdminResourcesView).toBeTruthy()
    expect(AdminOperationsView).toBeTruthy()
    expect(AdminInsightsView).toBeTruthy()
  })

  it('supports switching AdminAccessView to by-app batch ACL and calling updateAdminAppAcl', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const sessionStore = useSessionStore()
    sessionStore.$patch({
      authenticated: true,
      user: { user_id: 1, username: 'admin', display_name: '管理员', is_admin: true },
    })

    vi.spyOn(accessApi, 'listAdminUsers').mockResolvedValue({
      data: [
        { id: 2, username: 'eng1', display_name: '张工', department: '结构室', is_admin: false, is_active: true },
      ],
      headers: {},
    } as never)
    vi.spyOn(appsApi, 'listAdminApps').mockResolvedValue({
      data: [
        { id: 10, name: 'Fluent', is_active: true } as never,
      ],
      headers: {},
    } as never)
    vi.spyOn(accessApi, 'getAdminUserAcl').mockResolvedValue({
      data: { user_id: 2, app_ids: [10] },
      headers: {},
    } as never)
    const updateAppAclSpy = vi.spyOn(accessApi, 'updateAdminAppAcl').mockResolvedValue({
      data: { app_id: 10, user_ids: [2] },
      headers: {},
    } as never)

    const router = createPortalRouter(createMemoryHistory())
    await router.push('/admin/access?tab=acl')
    await router.isReady()

    const wrapper = mount(AdminAccessView, {
      global: { plugins: [pinia, router] },
    })
    await flushPromises()

    await wrapper.get('[data-testid="admin-acl-mode-by-app"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="admin-acl-app-save"]').trigger('click')
    await flushPromises()

    expect(updateAppAclSpy).toHaveBeenCalledWith(10, { user_ids: [2] })
  })
})
