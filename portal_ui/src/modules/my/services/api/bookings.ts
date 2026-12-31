import http from '@/services/http'
import type { BookingCreatePayload, BookingListQuery, BookingRecord } from '@/modules/my/types/bookings'

export function listBookings(params?: BookingListQuery) {
  if (!params || Object.keys(params).length === 0) {
    return http.get<BookingRecord[]>('/api/bookings')
  }
  return http.get<BookingRecord[]>('/api/bookings', { params })
}

export function createBooking(payload: BookingCreatePayload) {
  return http.post<BookingRecord>('/api/bookings', payload)
}

export function cancelBooking(bookingId: number) {
  return http.post<BookingRecord>(`/api/bookings/${bookingId}/cancel`)
}
