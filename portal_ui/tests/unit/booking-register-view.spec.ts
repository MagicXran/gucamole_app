import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'

import BookingRegisterView from '@/modules/my/views/BookingRegisterView.vue'
import { myRoutes } from '@/modules/my/routes'
import * as computeApi from '@/services/api/compute'
import { useSessionStore } from '@/stores/session'

const apiMocks = vi.hoisted(() => ({
  listBookings: vi.fn(),
  createBooking: vi.fn(),
  cancelBooking: vi.fn(),
}))

vi.mock('@/modules/my/services/api/bookings', () => apiMocks)

function buildRouter() {
  return createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/my/bookings', component: BookingRegisterView }],
  })
}

function todayAt(hour: number): string {
  const now = new Date()
  const y = now.getFullYear()
  const m = String(now.getMonth() + 1).padStart(2, '0')
  const d = String(now.getDate()).padStart(2, '0')
  return `${y}-${m}-${d} ${String(hour).padStart(2, '0')}:00:00`
}

describe('BookingRegisterView', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    vi.spyOn(computeApi, 'listRemoteApps').mockResolvedValue({ data: [], headers: {} } as never)
    apiMocks.listBookings.mockResolvedValue({
      data: [
        {
          id: 1,
          user_id: 7,
          app_name: 'Fluent',
          scheduled_for: todayAt(9),
          start_at: todayAt(9),
          end_at: todayAt(11),
          purpose: '算例复核',
          note: '上午先跑一轮',
          status: 'active',
          is_mine: true,
          user_display_name: '张工',
          user_department: '流体组',
          created_at: '2026-04-16 12:00:00',
          cancelled_at: null,
        },
        {
          id: 2,
          user_id: 8,
          app_name: 'COMSOL',
          scheduled_for: todayAt(14),
          start_at: todayAt(14),
          end_at: todayAt(16),
          purpose: '电磁热耦合',
          note: '',
          status: 'active',
          is_mine: false,
          user_display_name: '李工',
          user_department: '热工组',
          created_at: '2026-04-16 11:00:00',
          cancelled_at: null,
        },
      ],
      headers: {},
    } as never)
    apiMocks.createBooking.mockResolvedValue({
      data: {
        id: 3,
        user_id: 7,
        app_name: 'Abaqus',
        scheduled_for: '2026-04-21 13:30:00',
        start_at: '2026-04-21 13:30:00',
        end_at: '2026-04-21 15:30:00',
        purpose: '热处理仿真预约',
        note: '需要提前导入材料参数',
        status: 'active',
        is_mine: true,
        user_display_name: '张工',
        user_department: '流体组',
        created_at: '2026-04-16 14:00:00',
        cancelled_at: null,
      },
      headers: {},
    } as never)
    apiMocks.cancelBooking.mockResolvedValue({
      data: {
        id: 1,
        user_id: 7,
        app_name: 'Fluent',
        scheduled_for: todayAt(9),
        start_at: todayAt(9),
        end_at: todayAt(11),
        purpose: '算例复核',
        note: '上午先跑一轮',
        status: 'cancelled',
        is_mine: true,
        user_display_name: '张工',
        user_department: '流体组',
        created_at: '2026-04-16 12:00:00',
        cancelled_at: '2026-04-16 15:00:00',
      },
      headers: {},
    } as never)
  })

  it('replaces the placeholder route with the real booking view', () => {
    const bookingRoute = myRoutes.find((route) => route.path === '/my/bookings')

    expect(bookingRoute?.component).toBe(BookingRegisterView)
  })

  it('switches Day/Week/Month views, distinguishes mine vs others with color tones, creates and cancels bookings', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const sessionStore = useSessionStore()
    sessionStore.$patch({
      authenticated: true,
      user: { user_id: 7, username: 'zhang', display_name: '张工', is_admin: false },
    })

    const router = buildRouter()
    await router.push('/my/bookings')
    await router.isReady()

    const wrapper = mount(BookingRegisterView, {
      global: {
        plugins: [pinia, router],
      },
    })
    await flushPromises()

    expect(apiMocks.listBookings).toHaveBeenCalledTimes(1)
    expect(wrapper.text()).toContain('资源预约')
    expect(wrapper.find('[data-testid="calendar-week-view"]').exists()).toBe(true)

    // Verify mine vs other distinct styling classes & cancel boundary
    const mineItem = wrapper.get('[data-testid="booking-item-1"]')
    const otherItem = wrapper.get('[data-testid="booking-item-2"]')
    expect(mineItem.classes()).toContain('booking-tone--mine')
    expect(otherItem.classes()).toContain('booking-tone--other')
    expect(wrapper.find('[data-testid="booking-cancel-1"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="booking-cancel-2"]').exists()).toBe(false)

    // Switch to Day view and Month view
    await wrapper.get('[data-testid="booking-view-day"]').trigger('click')
    expect(wrapper.find('[data-testid="calendar-day-view"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="day-slot-9"]').text()).toContain('Fluent')

    await wrapper.get('[data-testid="booking-view-month"]').trigger('click')
    expect(wrapper.find('[data-testid="calendar-month-view"]').exists()).toBe(true)

    // Filter only mine
    await wrapper.get('[data-testid="booking-only-mine"]').setValue(true)
    expect(wrapper.find('[data-testid="booking-item-2"]').exists()).toBe(false)
    await wrapper.get('[data-testid="booking-only-mine"]').setValue(false)

    // View detail
    await wrapper.get('[data-testid="booking-view-1"]').trigger('click')
    expect(wrapper.get('[data-testid="booking-detail"]').text()).toContain('上午先跑一轮')

    // Create booking
    await wrapper.get('[data-testid="booking-open-create"]').trigger('click')
    await wrapper.get('[data-testid="booking-app-name"]').setValue('Abaqus')
    await wrapper.get('[data-testid="booking-scheduled-for"]').setValue('2026-04-21T13:30')
    await wrapper.get('[data-testid="booking-purpose"]').setValue('热处理仿真预约')
    await wrapper.get('[data-testid="booking-note"]').setValue('需要提前导入材料参数')
    await wrapper.get('[data-testid="booking-form-submit"]').trigger('submit')
    await flushPromises()

    expect(apiMocks.createBooking).toHaveBeenCalledWith({
      app_name: 'Abaqus',
      scheduled_for: '2026-04-21T13:30',
      purpose: '热处理仿真预约',
      note: '需要提前导入材料参数',
    })
    expect(wrapper.text()).toContain('Abaqus')

    // Cancel own booking
    await wrapper.get('[data-testid="booking-cancel-1"]').trigger('click')
    await flushPromises()

    expect(apiMocks.cancelBooking).toHaveBeenCalledWith(1)
    expect(wrapper.text()).toContain('2026-04-16 15:00:00')
  })
})
