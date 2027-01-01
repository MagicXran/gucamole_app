import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory } from 'vue-router'

import PlatformSdkTimelineView from '@/modules/sdk/views/PlatformSdkTimelineView.vue'
import SimulationAppSdkView from '@/modules/sdk/views/SimulationAppSdkView.vue'
import * as sdkApi from '@/modules/sdk/services/api/sdk'
import { createPortalRouter } from '@/router'
import { useSessionStore } from '@/stores/session'

describe('PlatformSdkTimelineView and SimulationAppSdkView', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.restoreAllMocks()
    useSessionStore().$patch({ authenticated: true })
  })

  it('renders platform version timeline with current marker, change tags, and download button', async () => {
    vi.spyOn(sdkApi, 'getPlatformSdkTimeline').mockResolvedValue({
      data: {
        package_id: 1,
        package_name: '平台 SDK',
        current_version: '2.1.0',
        items: [
          {
            id: 2,
            package_id: 1,
            version: '2.1.0',
            release_notes: '新增三卡片上传与 L2 生命周期网关',
            change_tags: ['新增能力', 'SDK 协议'],
            is_current_platform: true,
            released_at: '2027-01-15 10:00:00',
            assets: [
              {
                id: 501,
                version_id: 2,
                asset_kind: 'archive',
                display_name: 'nercar-app-sdk.js',
                download_url: '/sdk/nercar-app-sdk.js',
                size_bytes: 4096,
                sort_order: 10,
              },
            ],
          },
          {
            id: 1,
            package_id: 1,
            version: '2.0.0',
            release_notes: '基础架构升级',
            change_tags: ['架构升级'],
            is_current_platform: false,
            released_at: '2027-01-01 00:00:00',
            assets: [],
          },
        ],
      },
      headers: {},
    } as never)

    const wrapper = mount(PlatformSdkTimelineView)
    await flushPromises()

    expect(wrapper.text()).toContain('当前运行版本 v2.1.0')
    expect(wrapper.text()).toContain('新增三卡片上传与 L2 生命周期网关')
    expect(wrapper.text()).toContain('SDK 协议')
    expect(wrapper.text()).toContain('nercar-app-sdk.js')
    expect(wrapper.find('[data-testid="sdk-download-501"]').exists()).toBe(true)
  })

  it('renders SimulationAppSdkView matrix and endpoints without manifest requirement', async () => {
    vi.spyOn(sdkApi, 'getSdkPackages').mockResolvedValue({ data: [], headers: {} } as never)
    vi.spyOn(sdkApi, 'getSimulationAppSdkSpec').mockResolvedValue({
      data: {
        spec_version: '1.0.0',
        updated_at: '2027-01-01',
        runtime_matrix: [
          {
            runtime_kind: 'static_h5',
            title: '纯前端静态包',
            upload_formats: ['.zip'],
            l1_summary: '跨源沙箱打开',
            l2_summary: 'postMessage 桥接',
            security_note: '独立沙箱端口',
          },
        ],
        lifecycle_endpoints: [
          {
            method: 'POST',
            path: '/api/app-sdk/v1/tasks/{task_id}/progress',
            purpose: '上报进度',
            request_example: '{}',
            response_example: '{}',
          },
        ],
        local_env_vars: [{ name: 'NERCAR_TASK_ID', description: '任务 ID' }],
        error_codes: [{ code: 'invalid_launch_code', http: 401, meaning: '重放拦截' }],
      },
      headers: {},
    } as never)

    const router = createPortalRouter(createMemoryHistory())
    await router.push('/sdk/simulation-app')
    await router.isReady()

    const wrapper = mount(SimulationAppSdkView, { global: { plugins: [router] } })
    await flushPromises()

    expect(wrapper.text()).toContain('无需手写 manifest.json')
    expect(wrapper.text()).toContain('纯前端静态包')
    await wrapper.get('[data-testid="app-sdk-tab-endpoints"]').trigger('click')
    expect(wrapper.text()).toContain('/api/app-sdk/v1/tasks/{task_id}/progress')
    expect(wrapper.text()).toContain('NERCAR_TASK_ID')
    expect(wrapper.text()).toContain('invalid_launch_code')
  })
})
