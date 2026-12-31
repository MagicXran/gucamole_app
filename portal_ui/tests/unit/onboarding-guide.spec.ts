import { createPinia, setActivePinia } from 'pinia'
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory } from 'vue-router'

import OnboardingGuideModal from '@/shell/OnboardingGuideModal.vue'
import PortalShell from '@/shell/PortalShell.vue'
import {
  buildSoftwareLaunchHint,
  notifySoftwareLaunchHint,
  ONBOARDING_STORAGE_KEY,
  openOnboardingGuide,
  REMOTE_USER_SPACE_DISPLAY,
  REMOTE_USER_SPACE_UNC,
  resetOnboardingStateForTests,
  resolveSmartStepForContext,
} from '@/shell/useOnboardingGuide'
import { createPortalRouter } from '@/router'
import * as computeApi from '@/services/api/compute'
import { useSessionStore } from '@/stores/session'

describe('OnboardingGuideModal', () => {
  beforeEach(() => {
    window.localStorage.clear()
    resetOnboardingStateForTests()
    vi.restoreAllMocks()
  })

  afterEach(() => {
    document.body.innerHTML = ''
  })

  it('auto-opens once on non-admin portal pages and persists dismissal', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const router = createPortalRouter(createMemoryHistory())
    vi.spyOn(computeApi, 'listRemoteApps').mockResolvedValue({ data: [], headers: {} } as never)

    const sessionStore = useSessionStore()
    sessionStore.$patch({
      authenticated: true,
      user: {
        user_id: 2,
        username: 'demo',
        display_name: '演示用户',
        is_admin: false,
      },
      menuTree: [
        {
          key: 'compute',
          title: '计算资源',
          children: [{ key: 'compute-commercial', title: '商业软件', path: '/compute/commercial' }],
        },
      ],
    })

    await router.push('/compute/commercial')
    await router.isReady()

    const wrapper = mount(PortalShell, {
      attachTo: document.body,
      global: { plugins: [pinia, router] },
    })
    await flushPromises()

    expect(document.body.querySelector('[data-testid="onboarding-guide-modal"]')).not.toBeNull()

    const closeBtn = document.body.querySelector('[data-testid="onboarding-close-btn"]') as HTMLButtonElement
    closeBtn.click()
    await flushPromises()

    expect(document.body.querySelector('[data-testid="onboarding-guide-modal"]')).toBeNull()
    expect(window.localStorage.getItem(ONBOARDING_STORAGE_KEY)).toBe('1')
    wrapper.unmount()
  })

  it('navigates all 4 steps, highlights Workspace 上的 UserSpace, and copies UNC path', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(window.navigator, 'clipboard', {
      value: { writeText },
      configurable: true,
    })

    const router = createPortalRouter(createMemoryHistory())
    await router.push('/compute/commercial')
    await router.isReady()

    const wrapper = mount(OnboardingGuideModal, {
      attachTo: document.body,
      global: { plugins: [createPinia(), router] },
    })

    openOnboardingGuide(0)
    await flushPromises()
    expect(document.body.textContent).toContain('先把模型上传到「用户空间」')

    ;(document.body.querySelector('[data-testid="onboarding-step-tab-2"]') as HTMLButtonElement).click()
    await flushPromises()
    expect(document.body.textContent).toContain(REMOTE_USER_SPACE_DISPLAY)
    expect(document.body.textContent).toContain(REMOTE_USER_SPACE_UNC)

    ;(document.body.querySelector('[data-testid="onboarding-copy-unc"]') as HTMLButtonElement).click()
    await flushPromises()
    expect(writeText).toHaveBeenCalledWith(REMOTE_USER_SPACE_UNC)
    expect(document.body.textContent).toContain('已复制')

    ;(document.body.querySelector('[data-testid="onboarding-next-btn"]') as HTMLButtonElement).click()
    await flushPromises()
    expect(document.body.textContent).toContain('点软件右上角 ×，标签页自动关闭')

    ;(document.body.querySelector('[data-testid="onboarding-next-btn"]') as HTMLButtonElement).click()
    await flushPromises()
    expect(document.body.querySelector('[data-testid="onboarding-guide-modal"]')).toBeNull()
    expect(window.localStorage.getItem(ONBOARDING_STORAGE_KEY)).toBe('1')
    wrapper.unmount()
  })

  it('skips auto-open on admin pages', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const router = createPortalRouter(createMemoryHistory())
    const sessionStore = useSessionStore()
    sessionStore.$patch({
      authenticated: true,
      user: {
        user_id: 1,
        username: 'admin',
        display_name: '管理员',
        is_admin: true,
      },
      menuTree: [],
    })

    await router.push('/admin/apps')
    await router.isReady()

    const wrapper = mount(PortalShell, {
      attachTo: document.body,
      global: { plugins: [pinia, router] },
    })
    await flushPromises()

    expect(document.body.querySelector('[data-testid="onboarding-guide-modal"]')).toBeNull()
    wrapper.unmount()
  })

  it('provides software-aware launch hints and smart context step resolution', async () => {
    expect(resolveSmartStepForContext('/compute', false)).toBe(0)
    expect(resolveSmartStepForContext('/compute', true)).toBe(1)
    expect(resolveSmartStepForContext('/my/workspace', true)).toBe(2)

    const fluentHint = buildSoftwareLaunchHint('Fluent 2021 R1')
    expect(fluentHint.dialogKind).toBe('fluent_custom')
    expect(fluentHint.detail).toContain('U:')

    const router = createPortalRouter(createMemoryHistory())
    await router.push('/compute')
    await router.isReady()

    const wrapper = mount(OnboardingGuideModal, {
      attachTo: document.body,
      global: { plugins: [createPinia(), router] },
    })

    notifySoftwareLaunchHint('Fluent 2021 R1')
    await flushPromises()

    const toast = document.body.querySelector('[data-testid="software-launch-hint"]')
    expect(toast).not.toBeNull()
    expect(toast?.textContent).toContain('Fluent 2021 R1')
    expect(toast?.textContent).toContain('U:')
    wrapper.unmount()
  })
})
