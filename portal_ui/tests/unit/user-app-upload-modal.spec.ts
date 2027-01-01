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

    await wrapper.get('[data-testid="upload-name-input"]').setValue('公式计算器')
    await wrapper.get('[data-testid="upload-summary-input"]').setValue('纯前端钢材物性计算')
    const fileInput = wrapper.get('[data-testid="upload-file-input"]')
    const fakeFile = new File(['zip'], 'calc.zip', { type: 'application/zip' })
    Object.defineProperty(fileInput.element, 'files', { value: [fakeFile] })
    await fileInput.trigger('change')
    await flushPromises()

    expect(wrapper.get('[data-testid="upload-inspect-summary"]').text()).toContain('calc.zip')
    expect(wrapper.get('[data-testid="upload-entry-select"]').text()).toContain('index.html')

    await wrapper.get('[data-testid="upload-submit-review"]').trigger('click')
    await flushPromises()

    expect(createSpy).toHaveBeenCalledWith(
      expect.objectContaining({
        business_category: 'compute_tool',
        runtime_kind: 'static_h5',
        name: '公式计算器',
        entry_file: 'index.html',
        staged_upload_token: 'tok123',
      }),
    )
    expect(submitSpy).toHaveBeenCalledWith(9)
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
})
