import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import AdminUserAppPolicyCard from '@/modules/admin/components/AdminUserAppPolicyCard.vue'
import * as policyApi from '@/modules/admin/services/api/appPolicy'

describe('AdminUserAppPolicyCard', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })

  it('loads and saves user app dedup and version coexistence policies', async () => {
    vi.spyOn(policyApi, 'getAdminUserAppPolicies').mockResolvedValue({
      data: {
        disallow_duplicate_name: true,
        duplicate_name_scope: 'global',
        disallow_duplicate_artifact: true,
        version_coexistence_mode: 'single_replace',
        auto_purge_superseded_packages: true,
        private_h5_auto_publish: false,
        updated_by: 'admin',
        updated_at: '2027-01-01 10:00:00',
      },
      headers: {},
    } as never)

    const updateSpy = vi.spyOn(policyApi, 'updateAdminUserAppPolicies').mockResolvedValue({
      data: {
        disallow_duplicate_name: true,
        duplicate_name_scope: 'category',
        disallow_duplicate_artifact: true,
        version_coexistence_mode: 'strict_overwrite',
        auto_purge_superseded_packages: false,
        private_h5_auto_publish: false,
        updated_by: 'admin',
        updated_at: '2027-01-01 10:30:00',
      },
      headers: {},
    } as never)

    const wrapper = mount(AdminUserAppPolicyCard)
    await flushPromises()

    expect(wrapper.get('[data-testid="app-policy-dup-summary"]').text()).toContain('全局禁止')
    expect(wrapper.get('[data-testid="app-policy-version-summary"]').text()).toContain('新版本自动替换')

    await wrapper.get('[data-testid="app-policy-dup-name-scope"]').setValue('category')
    await wrapper.get('[data-testid="app-policy-mode-strict-overwrite"]').setValue(true)
    await wrapper.get('[data-testid="app-policy-auto-purge"]').setValue(false)
    await wrapper.get('[data-testid="app-policy-save"]').trigger('click')
    await flushPromises()

    expect(updateSpy).toHaveBeenCalledWith({
      disallow_duplicate_name: true,
      duplicate_name_scope: 'category',
      disallow_duplicate_artifact: true,
      version_coexistence_mode: 'strict_overwrite',
      auto_purge_superseded_packages: false,
      private_h5_auto_publish: false,
    })
    expect(wrapper.get('[data-testid="app-policy-success"]').text()).toContain('已保存并即时生效')
  })
})
