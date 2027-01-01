import { describe, expect, it } from 'vitest'

import {
  bookingsForDay,
  bookingsForHourSlot,
  buildBookingIcs,
  detectBookingConflicts,
  getCalendarWindow,
  isBookingMine,
  shiftAnchorDate,
} from '@/modules/my/utils/bookingCalendar'
import type { BookingRecord } from '@/modules/my/types/bookings'

const sampleBookings: BookingRecord[] = [
  {
    id: 1,
    user_id: 10,
    app_name: 'Fluent',
    scheduled_for: '2027-01-04 09:00:00',
    start_at: '2027-01-04 09:00:00',
    end_at: '2027-01-04 12:00:00',
    purpose: '稳态仿真',
    note: 'self',
    status: 'active',
    is_mine: true,
    user_display_name: '张工',
    created_at: null,
    cancelled_at: null,
  },
  {
    id: 2,
    user_id: 11,
    app_name: 'Fluent',
    scheduled_for: '2027-01-04 10:30:00',
    start_at: '2027-01-04 10:30:00',
    end_at: '2027-01-04 13:00:00',
    purpose: '瞬态算例',
    note: '',
    status: 'active',
    is_mine: false,
    user_display_name: '李工',
    created_at: null,
    cancelled_at: null,
  },
]

describe('bookingCalendar utilities', () => {
  it('computes Day, Week (Mon-Sun), and Month (42-day grid) windows accurately', () => {
    const anchor = new Date(2027, 0, 6) // Wednesday 2027-01-06
    const dayWin = getCalendarWindow('day', anchor)
    const weekWin = getCalendarWindow('week', anchor)
    const monthWin = getCalendarWindow('month', anchor)

    expect(dayWin.days).toHaveLength(1)
    expect(weekWin.days).toHaveLength(7)
    expect(weekWin.days[0].getDay()).toBe(1) // Monday
    expect(monthWin.days).toHaveLength(42)

    const nextWeek = shiftAnchorDate(anchor, 'week', 1)
    expect(nextWeek.getDate()).toBe(13)
  })

  it('filters bookings per day and hour slot and detects overlapping conflicts', () => {
    const monday = new Date(2027, 0, 4)
    expect(bookingsForDay(sampleBookings, monday)).toHaveLength(2)
    expect(bookingsForHourSlot(sampleBookings, monday, 9).map((b) => b.id)).toEqual([1])
    expect(bookingsForHourSlot(sampleBookings, monday, 11).map((b) => b.id)).toEqual([1, 2])
    expect(bookingsForHourSlot(sampleBookings, monday, 15)).toEqual([])

    const conflicts = detectBookingConflicts(sampleBookings, 'Fluent', '2027-01-04T11:00', '2027-01-04T12:00')
    expect(conflicts).toHaveLength(2)

    expect(isBookingMine(sampleBookings[0], 10)).toBe(true)
    expect(isBookingMine(sampleBookings[1], 10)).toBe(false)
  })

  it('builds a valid RFC 5545 .ics calendar payload for a booking', () => {
    const ics = buildBookingIcs(sampleBookings[0])
    expect(ics).toContain('BEGIN:VCALENDAR\r\n')
    expect(ics).toContain('BEGIN:VEVENT\r\n')
    expect(ics).toContain('UID:nercar-booking-1@portal.local\r\n')
    expect(ics).toContain('DTSTART:20270104T090000\r\n')
    expect(ics).toContain('DTEND:20270104T120000\r\n')
    expect(ics).toContain('SUMMARY:[仿真预约] Fluent\r\n')
    expect(ics).toContain('END:VCALENDAR\r\n')
  })
})
