import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { PORTAL_TOKEN_KEY, PORTAL_USER_KEY } from '@/constants/auth'
import LoginView from '@/modules/auth/views/LoginView.vue'
import { createPortalRouter } from '@/router'
import http from '@/services/http'
import * as sessionApi from '@/services/api/session'

describe('LoginView', () => {
  beforeEach(() => {
    localStorage.clear()
    vi.restoreAllMocks()
  })

  it('logs in, stores credentials, bootstraps session, and redirects to default landing route', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const router = createPortalRouter(createMemoryHistory())
    await router.push('/login')
    await router.isReady()

    vi.spyOn(http, 'post').mockResolvedValue({
      data: {
        token: 'jwt-123',
        user_id: 2,
        username: 'alice',
        display_name: 'Alice',
        is_admin: false,
      },
      headers: {},
    } as never)
    vi.spyOn(sessionApi, 'getSessionBootstrap').mockResolvedValue({
      data: {
        authenticated: true,
        auth_source: 'local',
        user: {
          user_id: 2,
          username: 'alice',
          display_name: 'Alice',
          is_admin: false,
        },
        capabilities: ['compute.view'],
        menu_tree: [
          {
            key: 'compute',
            title: '计算资源',
            children: [{ key: 'compute-commercial', title: '商业软件', path: '/compute/commercial' }],
          },
        ],
        org_context: {},
      },
      headers: {},
    } as never)

    const wrapper = mount(LoginView, {
      global: {
        plugins: [pinia, router],
      },
    })

    await wrapper.get('[data-testid="login-username"]').setValue('alice')
    await wrapper.get('[data-testid="login-password"]').setValue('secret')
    await wrapper.get('[data-testid="login-form"]').trigger('submit')
    await flushPromises()

    expect(localStorage.getItem(PORTAL_TOKEN_KEY)).toBe('jwt-123')
    expect(JSON.parse(localStorage.getItem(PORTAL_USER_KEY) || '{}').username).toBe('alice')
    expect(router.currentRoute.value.path).toBe('/compute/commercial')
  })

  it('displays backend error message when login fails', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const router = createPortalRouter(createMemoryHistory())
    await router.push('/login')
    await router.isReady()

    vi.spyOn(http, 'post').mockRejectedValue({
      response: {
        status: 401,
        data: { detail: '用户名或密码错误' },
      },
    })

    const wrapper = mount(LoginView, {
      global: {
        plugins: [pinia, router],
      },
    })

    await wrapper.get('[data-testid="login-username"]').setValue('alice')
    await wrapper.get('[data-testid="login-password"]').setValue('wrong')
    await wrapper.get('[data-testid="login-form"]').trigger('submit')
    await flushPromises()

    expect(wrapper.get('[data-testid="login-error"]').text()).toBe('用户名或密码错误')
    expect(localStorage.getItem(PORTAL_TOKEN_KEY)).toBeNull()
  })
})
