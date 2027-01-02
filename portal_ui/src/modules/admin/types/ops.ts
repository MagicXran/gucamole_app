export type AdminQueueItem = {
  queue_id: number
  pool_name: string
  display_name: string
  status: string
  created_at: string
  ready_expires_at: string
  cancel_reason: string
}

export type AdminQueueListResponse = {
  items: AdminQueueItem[]
}

export type AdminMonitorApp = {
  app_id: number
  app_name: string
  icon: string
  active_count: number
}

export type AdminMonitorOverview = {
  total_online: number
  total_sessions: number
  apps: AdminMonitorApp[]
}

export type AdminMonitorSession = {
  session_id: string
  display_name: string
  username: string
  app_name: string
  status: string
  started_at: string
  last_heartbeat: string
  duration_seconds: number
}

export type AdminMonitorSessionsResponse = {
  sessions: AdminMonitorSession[]
}
