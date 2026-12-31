export type BookingStatus = 'active' | 'cancelled' | string

export type BookingCalendarViewMode = 'day' | 'week' | 'month'

export type BookingRecord = {
  id: number
  user_id: number
  app_name: string
  pool_id?: number | null
  app_id?: number | null
  scheduled_for: string
  start_at?: string | null
  end_at?: string | null
  purpose: string
  note: string
  status: BookingStatus
  is_mine?: boolean
  user_display_name?: string
  user_department?: string
  created_at: string | null
  cancelled_at: string | null
}

export type BookingCreatePayload = {
  app_name: string
  scheduled_for: string
  start_at?: string
  end_at?: string
  pool_id?: number | null
  app_id?: number | null
  purpose: string
  note: string
}

export type BookingListQuery = {
  scope?: 'all' | 'mine'
  start?: string
  end?: string
  app_name?: string
  pool_id?: number
  include_cancelled?: boolean
}
