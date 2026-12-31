import http from '@/services/http'
import type { ComputeAppCard, PoolAttachmentResponse } from '@/types/compute'

export interface MyActiveSessionItem {
  session_id: string
  app_id: number
  pool_id: number | null
  app_name: string
  started_at: string
  last_heartbeat: string
  status: string
  duration_seconds: number
}

export function listRemoteApps() {
  return http.get<ComputeAppCard[]>('/api/remote-apps/')
}

export function getPoolAttachments(poolId: number) {
  return http.get<PoolAttachmentResponse>(`/api/app-attachments/pools/${poolId}`)
}

export function getMyActiveSessions() {
  return http.get<{ sessions: MyActiveSessionItem[] }>('/api/monitor/my-sessions')
}
