import http from '@/services/http'

import type {
  AppVersionDiffResponse,
  BusinessCategory,
  RuntimeKind,
  UploadInspectResult,
  UserAppDraftPayload,
  UserAppRecord,
} from '@/modules/apps/types'

export function listPlazaApps(params?: {
  business_category?: string
  runtime_kind?: string
  keyword?: string
}) {
  return http.get<{ items: UserAppRecord[] }>('/api/user-apps/plaza', { params })
}

export function listMyApps() {
  return http.get<{ items: UserAppRecord[] }>('/api/user-apps/mine')
}

export function checkDuplicateAppName(name: string, businessCategory: BusinessCategory, excludeAppId?: number) {
  return http.get<{ duplicate: boolean; existing_name: string | null }>('/api/user-apps/check-name', {
    params: {
      name,
      business_category: businessCategory,
      exclude_app_id: excludeAppId,
    },
  })
}

export function uploadAndInspectPackage(runtimeKind: RuntimeKind, file: File) {
  const formData = new FormData()
  formData.append('runtime_kind', runtimeKind)
  formData.append('file', file)
  return http.post<UploadInspectResult>('/api/user-apps/upload-inspect', formData, {
    headers: { 'Content-Type': 'multipart/form-data' },
  })
}

export function createUserAppDraft(payload: UserAppDraftPayload) {
  return http.post<{ app: UserAppRecord }>('/api/user-apps', payload)
}

export function updateUserAppDraft(appId: number, payload: Partial<UserAppDraftPayload>) {
  return http.put<{ app: UserAppRecord }>(`/api/user-apps/${appId}`, payload)
}

export function createUserAppRevision(appId: number, version: string) {
  return http.post<{ app: UserAppRecord; editing_version: Record<string, unknown> }>(
    `/api/user-apps/${appId}/revisions`,
    { version },
  )
}

export function submitUserAppReview(appId: number) {
  return http.post<{ app: UserAppRecord; auto_published?: boolean }>(`/api/user-apps/${appId}/submit`)
}

export function withdrawUserAppReview(appId: number) {
  return http.post<{ app: UserAppRecord }>(`/api/user-apps/${appId}/withdraw`)
}

export function authorUnpublishApp(appId: number) {
  return http.post<{ app: UserAppRecord }>(`/api/user-apps/${appId}/unpublish`)
}

export function authorRepublishApp(appId: number) {
  return http.post<{ app: UserAppRecord }>(`/api/user-apps/${appId}/republish`)
}

export function archiveUserApp(appId: number) {
  return http.delete<{ app: UserAppRecord }>(`/api/user-apps/${appId}`)
}

export function listAdminUserApps(status?: string) {
  return http.get<{ items: UserAppRecord[] }>('/api/admin/user-apps', {
    params: status ? { status } : undefined,
  })
}

export function getAdminUserAppDiff(appId: number) {
  return http.get<AppVersionDiffResponse>(`/api/admin/user-apps/${appId}/diff`)
}

export function approveAdminUserApp(appId: number, publishImmediately = true) {
  return http.post<{
    app: UserAppRecord
    sdk_credentials?: { client_id: string; client_secret: string }
  }>(`/api/admin/user-apps/${appId}/approve`, {
    publish_immediately: publishImmediately,
  })
}

export function launchUserApp(appId: number) {
  return http.post<{
    status: string
    redirect_url: string
    connection_name: string
    app_id: number
    app_name: string
    version: string
    runtime_kind: string
    integration_tier: string
    runner_alias: string
    rds_host: string
    task_id?: string | null
    sdk_endpoint?: string | null
  }>(`/api/user-apps/${appId}/launch`)
}

export function getUserAppCredentials(appId: number) {
  return http.get<{
    has_credentials: boolean
    client_id: string | null
    status: string
    last_used_at: string | null
  }>(`/api/user-apps/${appId}/credentials`)
}

export function rotateUserAppCredentials(appId: number) {
  return http.post<{ client_id: string; client_secret: string }>(`/api/user-apps/${appId}/credentials/rotate`)
}

export function rejectAdminUserApp(appId: number, reason: string) {
  return http.post(`/api/admin/user-apps/${appId}/reject`, { reason })
}

export function forceUnpublishAdminUserApp(appId: number, reason: string, terminateActiveTasks = false) {
  return http.post(`/api/admin/user-apps/${appId}/force-unpublish`, {
    reason,
    terminate_active_tasks: terminateActiveTasks,
  })
}
