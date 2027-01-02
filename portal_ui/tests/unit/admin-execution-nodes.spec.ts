import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import AdminExecutionNodesPanel from '@/modules/admin/components/AdminExecutionNodesPanel.vue'
import * as userAppsApi from '@/modules/apps/services/api/userApps'

describe('AdminExecutionNodesPanel', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.restoreAllMocks()
  })

  it('renders heterogeneous execution nodes and toggles runner_ready / health probe', async () => {
    vi.spyOn(userAppsApi, 'listExecutionNodes').mockResolvedValue({
      data: {
        items: [
          {
            id: 1,
            node_key: 'win-rds-01',
            display_name: 'Windows RDS #1 (10.0.9.108:3389)',
            os_type: 'windows',
            arch: 'x64',
            host: '10.0.9.108',
            port: 3389,
            protocol: 'rdp',
            runner_ready: true,
            capabilities: ['win_exe'],
            max_concurrent_sessions: 10,
            weight: 100,
            status: 'active',
            notes: '主力节点',
            last_health_status: 'healthy',
            last_health_message: 'TCP 10.0.9.108:3389 可达',
            active_userapp_sessions: 1,
            commercial_active_sessions: 2,
          },
          {
            id: 2,
            node_key: 'linux-portal-local',
            display_name: 'Linux 本机容器节点',
            os_type: 'linux',
            arch: 'x64',
            host: '127.0.0.1',
            port: 0,
            protocol: 'docker_local',
            runner_ready: false,
            capabilities: ['linux_bin', 'gui_vnc', 'headless_batch'],
            max_concurrent_sessions: 2,
            weight: 50,
            status: 'active',
            notes: '硬限 2C/2G',
            last_health_status: 'unknown',
            active_userapp_sessions: 0,
            commercial_active_sessions: 0,
          },
        ],
      },
      headers: {},
    } as never)

    const updateSpy = vi.spyOn(userAppsApi, 'updateExecutionNode').mockResolvedValue({
      data: { node: { id: 2, node_key: 'linux-portal-local', runner_ready: true } },
      headers: {},
    } as never)
    const probeSpy = vi.spyOn(userAppsApi, 'probeExecutionNode').mockResolvedValue({
      data: { node: { id: 1, node_key: 'win-rds-01', last_health_status: 'healthy', last_health_message: 'ok' } },
      headers: {},
    } as never)

    const wrapper = mount(AdminExecutionNodesPanel)
    await flushPromises()

    expect(wrapper.find('[data-testid="exec-node-row-win-rds-01"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="exec-node-row-linux-portal-local"]').exists()).toBe(true)

    await wrapper.get('[data-testid="toggle-ready-linux-portal-local"]').trigger('click')
    await flushPromises()
    expect(updateSpy).toHaveBeenCalledWith(2, { runner_ready: true })

    await wrapper.get('[data-testid="probe-node-win-rds-01"]').trigger('click')
    await flushPromises()
    expect(probeSpy).toHaveBeenCalledWith(1)
  })
})
