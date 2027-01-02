import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory } from 'vue-router'

import AppUploadCategoryCards from '@/modules/apps/components/AppUploadCategoryCards.vue'
import AppUploadFormModal from '@/modules/apps/components/AppUploadFormModal.vue'
import * as userAppsApi from '@/modules/apps/services/api/userApps'
import SimulationAppsHubView from '@/modules/apps/views/SimulationAppsHubView.vue'
import { createPortalRouter } from '@/router'

describe('Three-card no-manifest app upload flow', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.restoreAllMocks()
  })

  it('renders all three business category upload cards and emits selection', async () => {
    const wrapper = mount(AppUploadCategoryCards)
    await wrapper.get('[data-testid="upload-card-simulation_resource"]').trigger('click')
    await wrapper.get('[data-testid="upload-card-simulation_app"]').trigger('click')
    await wrapper.get('[data-testid="upload-card-compute_tool"]').trigger('click')

    expect(wrapper.emitted('select')).toEqual([
      ['simulation_resource'],
      ['simulation_app'],
      ['compute_tool'],
    ])
  })

  it('auto-populates detected html entry dropdown and submits without manifest.json', async () => {
    vi.spyOn(userAppsApi, 'checkDuplicateAppName').mockResolvedValue({
      data: { duplicate: false, existing_name: null },
      headers: {},
    } as never)
    vi.spyOn(userAppsApi, 'uploadAndInspectPackage').mockResolvedValue({
      data: {
        staged_upload_token: 'tok123',
        sha256: 'deadbeef0000',
        size_bytes: 1024,
        original_filename: 'calc.zip',
        runtime_kind: 'static_h5',
        html_candidates: ['index.html', 'demo.html'],
        exe_candidates: [],
        exec_candidates: [],
        suggested_entry: 'index.html',
        needed_libraries: [],
      },
      headers: {},
    } as never)
    const createSpy = vi.spyOn(userAppsApi, 'createUserAppDraft').mockResolvedValue({
      data: { app: { id: 9, name: '公式计算器' } },
      headers: {},
    } as never)
    const submitSpy = vi.spyOn(userAppsApi, 'submitUserAppReview').mockResolvedValue({
      data: { app: { id: 9 }, auto_published: false },
      headers: {},
    } as never)

    const wrapper = mount(AppUploadFormModal, {
      props: { open: true, category: 'compute_tool' },
    })
    await flushPromises()

    expect(wrapper.find('[data-testid="upload-tier-select"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="upload-tier-readonly"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="upload-advanced-sdk"]').exists()).toBe(false)

    await wrapper.get('[data-testid="upload-name-input"]').setValue('公式计算器')
    await wrapper.get('[data-testid="upload-summary-input"]').setValue('纯前端钢材物性计算')
    const fileInput = wrapper.get('[data-testid="upload-file-input"]')
    const fakeFile = new File(['zip'], 'calc.zip', { type: 'application/zip' })
    Object.defineProperty(fileInput.element, 'files', { value: [fakeFile] })
    await fileInput.trigger('change')
    await flushPromises()

    expect(wrapper.get('[data-testid="upload-inspect-summary"]').text()).toContain('calc.zip')
    expect(wrapper.get('[data-testid="upload-entry-select"]').text()).toContain('index.html')
    expect(wrapper.get('[data-testid="upload-multi-entry-hint"]').text()).toContain('2 个入口文件')

    await wrapper.get('[data-testid="upload-entry-select"]').setValue('demo.html')
    await wrapper.get('[data-testid="upload-submit-review"]').trigger('click')
    await flushPromises()

    expect(createSpy).toHaveBeenCalledWith(
      expect.objectContaining({
        business_category: 'compute_tool',
        runtime_kind: 'static_h5',
        sdk_mode: 'disabled',
        integration_tier: 'tier1_launch',
        name: '公式计算器',
        entry_file: 'demo.html',
        staged_upload_token: 'tok123',
      }),
    )
    expect(submitSpy).toHaveBeenCalledWith(9)
  })

  it('hides required tier selector on simulation_app and auto-expands advanced SDK section when detected', async () => {
    vi.spyOn(userAppsApi, 'checkDuplicateAppName').mockResolvedValue({
      data: { duplicate: false, existing_name: null },
      headers: {},
    } as never)
    vi.spyOn(userAppsApi, 'uploadAndInspectPackage').mockResolvedValue({
      data: {
        staged_upload_token: 'tok_sdk',
        sha256: 'abc123456789',
        size_bytes: 2048,
        original_filename: 'solver.zip',
        runtime_kind: 'static_h5',
        html_candidates: ['index.html'],
        exe_candidates: [],
        exec_candidates: [],
        suggested_entry: 'index.html',
        needed_libraries: [],
        sdk_detection: {
          detected: true,
          markers: ['nercar-app-sdk.js'],
          recommended_tier: 'tier2_sdk',
          confidence: 'high',
          note: '已自动识别平台 SDK 接入特征（nercar-app-sdk.js），将按 L2 受控模式接入。',
        },
      },
      headers: {},
    } as never)
    const createSpy = vi.spyOn(userAppsApi, 'createUserAppDraft').mockResolvedValue({
      data: { app: { id: 15, name: 'SDK应用' } },
      headers: {},
    } as never)
    vi.spyOn(userAppsApi, 'submitUserAppReview').mockResolvedValue({
      data: { app: { id: 15 }, auto_published: false },
      headers: {},
    } as never)

    const wrapper = mount(AppUploadFormModal, {
      props: { open: true, category: 'simulation_app' },
    })
    await flushPromises()

    expect(wrapper.find('[data-testid="upload-tier-select"]').exists()).toBe(false)
    const details = wrapper.get('[data-testid="upload-advanced-sdk"]').element as HTMLDetailsElement
    expect(details.open).toBe(false)

    await wrapper.get('[data-testid="upload-name-input"]').setValue('SDK应用')
    await wrapper.get('[data-testid="upload-summary-input"]').setValue('自动探测 SDK 接入')
    const fileInput = wrapper.get('[data-testid="upload-file-input"]')
    Object.defineProperty(fileInput.element, 'files', { value: [new File(['zip'], 'solver.zip', { type: 'application/zip' })] })
    await fileInput.trigger('change')
    await flushPromises()

    expect(wrapper.get('[data-testid="upload-sdk-detection-note"]').text()).toContain('nercar-app-sdk.js')
    expect((wrapper.get('[data-testid="upload-advanced-sdk"]').element as HTMLDetailsElement).open).toBe(true)

    await wrapper.get('[data-testid="upload-submit-review"]').trigger('click')
    await flushPromises()
    expect(createSpy).toHaveBeenCalledWith(
      expect.objectContaining({
        sdk_mode: 'auto',
        integration_tier: 'tier1_launch',
      }),
    )
  })

  it('shows SDK credentials button for auto L1 simulation apps and hides it for compute_tool', async () => {
    vi.spyOn(userAppsApi, 'listPlazaApps').mockResolvedValue({ data: { items: [] }, headers: {} } as never)
    vi.spyOn(userAppsApi, 'listMyApps').mockResolvedValue({
      data: {
        items: [
          {
            id: 41,
            app_key: 'u-41',
            app_code: 'ext-l1',
            name: '外部L1系统',
            business_category: 'simulation_app',
            runtime_kind: 'external_web',
            integration_tier: 'tier1_launch',
            sdk_mode: 'auto',
            sdk_status: 'l1_only',
            visibility: 'public',
            icon: 'globe',
            summary: 'ok',
            review_status: 'published',
            published_version: '1.0.0',
          },
          {
            id: 42,
            app_key: 'u-42',
            app_code: 'tool-l1',
            name: '纯计算工具',
            business_category: 'compute_tool',
            runtime_kind: 'static_h5',
            integration_tier: 'tier1_launch',
            sdk_mode: 'disabled',
            sdk_status: 'l1_only',
            visibility: 'public',
            icon: 'calculate',
            summary: 'ok',
            review_status: 'published',
            published_version: '1.0.0',
          },
        ],
      },
      headers: {},
    } as never)

    const router = createPortalRouter(createMemoryHistory())
    await router.push('/apps')
    await router.isReady()
    const wrapper = mount(SimulationAppsHubView, { global: { plugins: [router] } })
    await flushPromises()
    await wrapper.get('[data-testid="apps-hub-tab-manage"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-testid="app-credentials-btn-41"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="app-credentials-btn-42"]').exists()).toBe(false)
  })

  it('overrides default JSON Content-Type header with multipart/form-data for FormData uploads', async () => {
    const { default: http } = await import('@/services/http')
    const captured: Array<{ headers: Record<string, unknown>; isFormData: boolean }> = []
    const originalAdapter = http.defaults.adapter
    http.defaults.adapter = async (config) => {
      captured.push({
        headers: config.headers as unknown as Record<string, unknown>,
        isFormData: config.data instanceof FormData,
      })
      return {
        data: { staged_upload_token: 'ok' },
        status: 200,
        statusText: 'OK',
        headers: {},
        config,
      }
    }
    try {
      await userAppsApi.uploadAndInspectPackage(
        'static_h5',
        new File(['zip'], 'multi.zip', { type: 'application/zip' }),
      )
    } finally {
      http.defaults.adapter = originalAdapter
    }
    expect(captured).toHaveLength(1)
    expect(captured[0].isFormData).toBe(true)
    const contentType =
      typeof (captured[0].headers as { get?: (key: string) => unknown }).get === 'function'
        ? (captured[0].headers as { get: (key: string) => unknown }).get('Content-Type')
        : captured[0].headers['Content-Type']
    expect(contentType).toBe('multipart/form-data')
  })

  it('switches SimulationAppsHubView to upload management tab and displays three cards', async () => {
    vi.spyOn(userAppsApi, 'listPlazaApps').mockResolvedValue({ data: { items: [] }, headers: {} } as never)
    vi.spyOn(userAppsApi, 'listMyApps').mockResolvedValue({ data: { items: [] }, headers: {} } as never)

    const router = createPortalRouter(createMemoryHistory())
    await router.push('/apps')
    await router.isReady()
    const wrapper = mount(SimulationAppsHubView, { global: { plugins: [router] } })
    await flushPromises()

    await wrapper.get('[data-testid="apps-hub-tab-manage"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="upload-card-simulation_resource"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="upload-card-simulation_app"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="upload-card-compute_tool"]').exists()).toBe(true)
  })

  it('rejects non-PE .exe locally before uploading any bytes', async () => {
    const fakeNonPe = new File([new Uint8Array(128)], 'broken.exe', { type: 'application/octet-stream' })
    const err = await userAppsApi.precheckPackageFileLocally('win_exe', fakeNonPe)
    expect(err).toContain('MZ')

    const validPe = new Uint8Array(128)
    validPe[0] = 0x4d
    validPe[1] = 0x5a
    validPe[0x3c] = 0x40
    validPe[0x40] = 0x50
    validPe[0x41] = 0x45
    const ok = await userAppsApi.precheckPackageFileLocally(
      'win_exe',
      new File([validPe], 'good.exe', { type: 'application/octet-stream' }),
    )
    expect(ok).toBeNull()
  })

  it('uses chunked upload flow above threshold and emits progress updates', async () => {
    const { default: http } = await import('@/services/http')
    const calls: string[] = []
    const originalAdapter = http.defaults.adapter
    http.defaults.adapter = async (config) => {
      const url = String(config.url || '')
      calls.push(url)
      if (url === '/api/user-apps/upload/init') {
        return {
          data: { upload_id: 'a'.repeat(32), offset: 0, chunk_size: 4, already_complete: false },
          status: 200,
          statusText: 'OK',
          headers: {},
          config,
        }
      }
      if (url === '/api/user-apps/upload/chunk') {
        const fd = config.data as FormData
        const off = Number(fd.get('offset') || 0)
        const nextOff = Math.min(10, off + 4)
        return {
          data: { upload_id: 'a'.repeat(32), offset: nextOff, complete: nextOff >= 10 },
          status: 200,
          statusText: 'OK',
          headers: {},
          config,
        }
      }
      if (url === '/api/user-apps/upload/complete') {
        return {
          data: {
            staged_upload_token: 'a'.repeat(32),
            sha256: 'b'.repeat(64),
            size_bytes: 10,
            original_filename: 'big.exe',
            runtime_kind: 'win_exe',
            html_candidates: [],
            exe_candidates: ['big.exe'],
            exec_candidates: [],
            suggested_entry: 'big.exe',
            needed_libraries: [],
          },
          status: 200,
          statusText: 'OK',
          headers: {},
          config,
        }
      }
      throw new Error(`Unexpected url ${url}`)
    }
    const phases: string[] = []
    try {
      const res = await userAppsApi.uploadAndInspectPackage(
        'win_exe',
        new File([new Uint8Array(10)], 'big.exe'),
        {
          chunkThresholdBytes: 5,
          onProgress: (st) => phases.push(st.phase),
        },
      )
      expect(res.data.staged_upload_token).toBe('a'.repeat(32))
    } finally {
      http.defaults.adapter = originalAdapter
    }
    expect(calls).toEqual([
      '/api/user-apps/upload/init',
      '/api/user-apps/upload/chunk',
      '/api/user-apps/upload/chunk',
      '/api/user-apps/upload/chunk',
      '/api/user-apps/upload/complete',
    ])
    expect(phases).toContain('uploading')
    expect(phases).toContain('inspecting')
  })
})
