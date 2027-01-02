import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory } from 'vue-router'

import WebAppHostView from '@/modules/apps/views/WebAppHostView.vue'
import { createPortalRouter } from '@/router'
import http from '@/services/http'

describe('WebAppHostView cross-origin bridge and L2 task drawer', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.restoreAllMocks()
  })

  it('opens L2 task drawer, renders VTK preview link, and ignores mismatched postMessage origins', async () => {
    const postSpy = vi.spyOn(http, 'post').mockImplementation(async (url: string) => {
      if (url === '/api/app-sdk/v1/auth/issue-launch-code') {
        return {
          data: {
            app_id: 12,
            app_name: '板坯温度H5',
            runtime_kind: 'static_h5',
            integration_tier: 'tier2_sdk',
            open_mode: 'embedded',
            launch_url: 'http://10.0.9.93:8881/slab/v1.0.0/index.html',
            target_origin: 'http://10.0.9.93:8881',
          },
        } as never
      }
      return { data: { ok: true } } as never
    })
    vi.spyOn(http, 'get').mockImplementation(async (url: string) => {
      if (url === '/api/app-sdk/v1/tasks') {
        return {
          data: {
            items: [
              { task_id: 'sdk_t1', status: 'running', progress_percent: 65, stage_label: '迭代求解' },
            ],
          },
        } as never
      }
      if (url === '/api/app-sdk/v1/tasks/sdk_t1') {
        return {
          data: {
            task_id: 'sdk_t1',
            status: 'running',
            progress_percent: 65,
            stage_label: '迭代求解',
            logs: [{ seq_no: 1, level: 'info', message: 'step 65' }],
            artifacts: [{ id: 1, display_name: 'result.vtp', relative_path: 'Output/sdk_t1/result.vtp' }],
          },
        } as never
      }
      return { data: {} } as never
    })

    const router = createPortalRouter(createMemoryHistory())
    await router.push('/apps/12/run')
    await router.isReady()

    const wrapper = mount(WebAppHostView, { global: { plugins: [router] } })
    await flushPromises()

    expect(wrapper.find('[data-testid="app-task-lifecycle-drawer"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('迭代求解')
    expect(wrapper.text()).toContain('65%')

    // Mismatched origin message must be ignored completely (no /api/app-sdk/v1/tasks POST).
    const frameEl = wrapper.get('iframe').element as HTMLIFrameElement
    window.dispatchEvent(
      new MessageEvent('message', {
        origin: 'http://evil.example.test',
        source: frameEl.contentWindow,
        data: { channel: 'nercar-app-sdk-v1', type: 'request', id: 'req_1', action: 'task.create', payload: {} },
      }),
    )
    await flushPromises()
    expect(postSpy).not.toHaveBeenCalledWith('/api/app-sdk/v1/tasks', expect.anything())

    // Opening task detail shows 3D viewer link for .vtp artifact.
    const detailBtn = wrapper.findAll('button').find((b) => b.text().includes('日志与产物'))
    expect(detailBtn).toBeTruthy()
    await detailBtn!.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('step 65')
    expect(wrapper.text()).toContain('result.vtp')
    expect(wrapper.text()).toContain('3D 预览')
  })

  it('keeps L1 drawer closed until trusted iframe postMessage handshake upgrades app to L2', async () => {
    const postSpy = vi.spyOn(http, 'post').mockImplementation(async (url: string) => {
      if (url === '/api/app-sdk/v1/auth/issue-launch-code') {
        return {
          data: {
            app_id: 21,
            app_name: '自动识别H5',
            business_category: 'simulation_app',
            runtime_kind: 'static_h5',
            integration_tier: 'tier1_launch',
            sdk_mode: 'auto',
            sdk_status: 'l1_only',
            open_mode: 'embedded',
            launch_url: 'http://10.0.9.93:8881/auto/v1.0.0/index.html',
            target_origin: 'http://10.0.9.93:8881',
          },
        } as never
      }
      return { data: { upgraded: true } } as never
    })
    vi.spyOn(http, 'get').mockResolvedValue({ data: { items: [] } } as never)

    const router = createPortalRouter(createMemoryHistory())
    await router.push('/apps/21/run')
    await router.isReady()

    const wrapper = mount(WebAppHostView, { global: { plugins: [router] } })
    await flushPromises()
    expect(wrapper.find('[data-testid="app-task-lifecycle-drawer"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('L1 轻量打开')

    const frameEl = wrapper.get('iframe').element as HTMLIFrameElement
    // Untrusted origin must not upgrade
    window.dispatchEvent(
      new MessageEvent('message', {
        origin: 'http://evil.example.test',
        source: frameEl.contentWindow,
        data: { channel: 'nercar-app-sdk-v1', type: 'request', id: 'req_bad', action: 'init', payload: {} },
      }),
    )
    await flushPromises()
    expect(wrapper.find('[data-testid="app-task-lifecycle-drawer"]').exists()).toBe(false)

    // Trusted origin init upgrades UI and calls sdk-verified endpoint
    window.dispatchEvent(
      new MessageEvent('message', {
        origin: 'http://10.0.9.93:8881',
        source: frameEl.contentWindow,
        data: { channel: 'nercar-app-sdk-v1', type: 'request', id: 'req_ok', action: 'init', payload: {} },
      }),
    )
    await flushPromises()
    expect(wrapper.find('[data-testid="app-task-lifecycle-drawer"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('L2 SDK 受控')
    expect(postSpy).toHaveBeenCalledWith('/api/app-sdk/v1/apps/21/sdk-verified')
  })
})
