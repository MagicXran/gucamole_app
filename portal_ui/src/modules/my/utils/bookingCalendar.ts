import type { BookingCalendarViewMode, BookingRecord } from '@/modules/my/types/bookings'

export const DEFAULT_BOOKING_DURATION_MS = 2 * 60 * 60 * 1000
export const CALENDAR_HOURS = Array.from({ length: 15 }, (_, idx) => idx + 8) // 08:00 - 22:00
export const WEEKDAY_LABELS = ['周一', '周二', '周三', '周四', '周五', '周六', '周日'] as const

function pad2(value: number): string {
  return String(value).padStart(2, '0')
}

export function formatApiDateTime(date: Date): string {
  return `${date.getFullYear()}-${pad2(date.getMonth() + 1)}-${pad2(date.getDate())} ${pad2(date.getHours())}:${pad2(date.getMinutes())}:${pad2(date.getSeconds())}`
}

export function formatDateTimeLocal(date: Date): string {
  return `${date.getFullYear()}-${pad2(date.getMonth() + 1)}-${pad2(date.getDate())}T${pad2(date.getHours())}:${pad2(date.getMinutes())}`
}

export function formatDateKey(date: Date): string {
  return `${date.getFullYear()}-${pad2(date.getMonth() + 1)}-${pad2(date.getDate())}`
}

export function parseBookingDateTime(raw: string | null | undefined): Date | null {
  if (!raw) return null
  const normalized = String(raw).trim().replace(' ', 'T')
  const parsed = new Date(normalized)
  if (!Number.isNaN(parsed.getTime())) {
    return parsed
  }
  const match = normalized.match(/^(\d{4})-(\d{2})-(\d{2})(?:T(\d{2}):(\d{2})(?::(\d{2}))?)?/)
  if (!match) return null
  return new Date(
    Number(match[1]),
    Number(match[2]) - 1,
    Number(match[3]),
    Number(match[4] || 0),
    Number(match[5] || 0),
    Number(match[6] || 0),
  )
}

export function resolveBookingInterval(booking: BookingRecord): { start: Date; end: Date } | null {
  const start = parseBookingDateTime(booking.start_at || booking.scheduled_for)
  if (!start) return null
  const parsedEnd = parseBookingDateTime(booking.end_at)
  const end =
    parsedEnd && parsedEnd.getTime() > start.getTime()
      ? parsedEnd
      : new Date(start.getTime() + DEFAULT_BOOKING_DURATION_MS)
  return { start, end }
}

export function isBookingMine(booking: BookingRecord, currentUserId?: number | null): boolean {
  if (typeof booking.is_mine === 'boolean') {
    return booking.is_mine
  }
  if (currentUserId == null) {
    return true
  }
  return Number(booking.user_id) === Number(currentUserId)
}

export function startOfDay(date: Date): Date {
  return new Date(date.getFullYear(), date.getMonth(), date.getDate(), 0, 0, 0, 0)
}

export function startOfWeekMonday(date: Date): Date {
  const dayStart = startOfDay(date)
  const weekday = (dayStart.getDay() + 6) % 7 // Monday = 0
  dayStart.setDate(dayStart.getDate() - weekday)
  return dayStart
}

export function addDays(date: Date, days: number): Date {
  const next = new Date(date.getTime())
  next.setDate(next.getDate() + days)
  return next
}

export function shiftAnchorDate(anchor: Date, mode: BookingCalendarViewMode, step: -1 | 1): Date {
  if (mode === 'day') return addDays(anchor, step)
  if (mode === 'week') return addDays(anchor, step * 7)
  return new Date(anchor.getFullYear(), anchor.getMonth() + step, 1)
}

export interface CalendarWindow {
  start: Date
  end: Date
  days: Date[]
  title: string
}

export function getCalendarWindow(mode: BookingCalendarViewMode, anchor: Date): CalendarWindow {
  if (mode === 'day') {
    const start = startOfDay(anchor)
    const end = addDays(start, 1)
    const weekday = WEEKDAY_LABELS[(start.getDay() + 6) % 7]
    return {
      start,
      end,
      days: [start],
      title: `${start.getFullYear()}年${start.getMonth() + 1}月${start.getDate()}日 ${weekday}`,
    }
  }

  if (mode === 'week') {
    const start = startOfWeekMonday(anchor)
    const end = addDays(start, 7)
    const lastDay = addDays(start, 6)
    const days = Array.from({ length: 7 }, (_, i) => addDays(start, i))
    return {
      start,
      end,
      days,
      title: `${start.getFullYear()}年${start.getMonth() + 1}月${start.getDate()}日 – ${lastDay.getMonth() + 1}月${lastDay.getDate()}日`,
    }
  }

  // Month grid: 42 cells (6 weeks) starting Monday of the week containing the 1st
  const firstOfMonth = new Date(anchor.getFullYear(), anchor.getMonth(), 1)
  const gridStart = startOfWeekMonday(firstOfMonth)
  const days = Array.from({ length: 42 }, (_, i) => addDays(gridStart, i))
  const gridEnd = addDays(gridStart, 42)
  return {
    start: gridStart,
    end: gridEnd,
    days,
    title: `${anchor.getFullYear()}年${anchor.getMonth() + 1}月`,
  }
}

export function bookingsOverlappingRange(
  bookings: BookingRecord[],
  rangeStart: Date,
  rangeEnd: Date,
): BookingRecord[] {
  const startMs = rangeStart.getTime()
  const endMs = rangeEnd.getTime()
  return bookings.filter((booking) => {
    const interval = resolveBookingInterval(booking)
    if (!interval) return false
    return interval.end.getTime() > startMs && interval.start.getTime() < endMs
  })
}

export function bookingsForDay(bookings: BookingRecord[], day: Date): BookingRecord[] {
  const dayStart = startOfDay(day)
  const dayEnd = addDays(dayStart, 1)
  return bookingsOverlappingRange(bookings, dayStart, dayEnd).sort((a, b) => {
    const ia = resolveBookingInterval(a)
    const ib = resolveBookingInterval(b)
    return (ia?.start.getTime() || 0) - (ib?.start.getTime() || 0)
  })
}

export function bookingsForHourSlot(bookings: BookingRecord[], day: Date, hour: number): BookingRecord[] {
  const slotStart = new Date(day.getFullYear(), day.getMonth(), day.getDate(), hour, 0, 0, 0)
  const slotEnd = new Date(day.getFullYear(), day.getMonth(), day.getDate(), hour + 1, 0, 0, 0)
  return bookingsOverlappingRange(bookings, slotStart, slotEnd)
}

export function formatTimeRange(booking: BookingRecord): string {
  const interval = resolveBookingInterval(booking)
  if (!interval) return booking.scheduled_for || ''
  const sameDay = formatDateKey(interval.start) === formatDateKey(interval.end)
  const startTime = `${pad2(interval.start.getHours())}:${pad2(interval.start.getMinutes())}`
  const endTime = `${pad2(interval.end.getHours())}:${pad2(interval.end.getMinutes())}`
  if (sameDay) {
    return `${startTime}–${endTime}`
  }
  return `${interval.start.getMonth() + 1}/${interval.start.getDate()} ${startTime}–${interval.end.getMonth() + 1}/${interval.end.getDate()} ${endTime}`
}

export function detectBookingConflicts(
  bookings: BookingRecord[],
  appName: string,
  startRaw: string,
  endRaw?: string,
): BookingRecord[] {
  const targetApp = appName.trim().toLowerCase()
  const start = parseBookingDateTime(startRaw)
  if (!targetApp || !start) return []
  const parsedEnd = parseBookingDateTime(endRaw)
  const end =
    parsedEnd && parsedEnd.getTime() > start.getTime()
      ? parsedEnd
      : new Date(start.getTime() + DEFAULT_BOOKING_DURATION_MS)
  return bookingsOverlappingRange(
    bookings.filter(
      (item) => item.status === 'active' && item.app_name.trim().toLowerCase() === targetApp,
    ),
    start,
    end,
  )
}

function formatIcsLocalDateTime(date: Date): string {
  return `${date.getFullYear()}${pad2(date.getMonth() + 1)}${pad2(date.getDate())}T${pad2(date.getHours())}${pad2(date.getMinutes())}${pad2(date.getSeconds())}`
}

function escapeIcsText(value: string): string {
  return value
    .replace(/\\/g, '\\\\')
    .replace(/\r?\n/g, '\\n')
    .replace(/;/g, '\\;')
    .replace(/,/g, '\\,')
}

export function buildBookingIcs(booking: BookingRecord): string {
  const interval = resolveBookingInterval(booking)
  const start = interval?.start ?? new Date()
  const end = interval?.end ?? new Date(start.getTime() + DEFAULT_BOOKING_DURATION_MS)
  const stamp = formatIcsLocalDateTime(new Date())
  const summary = escapeIcsText(`[仿真预约] ${booking.app_name}`)
  const descParts = [
    `用途：${booking.purpose || '未填写'}`,
    booking.user_display_name ? `预约人：${booking.user_display_name}` : '',
    booking.user_department ? `部门：${booking.user_department}` : '',
    booking.note ? `备注：${booking.note}` : '',
  ].filter(Boolean)
  const description = escapeIcsText(descParts.join('\n'))

  return [
    'BEGIN:VCALENDAR',
    'VERSION:2.0',
    'PRODID:-//NanGang//Simulation Portal Booking//ZH',
    'CALSCALE:GREGORIAN',
    'BEGIN:VEVENT',
    `UID:nercar-booking-${booking.id}@portal.local`,
    `DTSTAMP:${stamp}`,
    `DTSTART:${formatIcsLocalDateTime(start)}`,
    `DTEND:${formatIcsLocalDateTime(end)}`,
    `SUMMARY:${summary}`,
    `DESCRIPTION:${description}`,
    'END:VEVENT',
    'END:VCALENDAR',
    '',
  ].join('\r\n')
}

export function downloadBookingIcs(booking: BookingRecord): void {
  const content = buildBookingIcs(booking)
  const blob = new Blob([content], { type: 'text/calendar;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `booking-${booking.id}-${booking.app_name.replace(/[^a-zA-Z0-9\u4e00-\u9fa5_-]+/g, '_')}.ics`
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}
