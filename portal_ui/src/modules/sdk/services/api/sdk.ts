import http from '@/services/http'

import type {
  PlatformTimelineResponse,
  SdkAsset,
  SdkPackageDetail,
  SdkPackageKind,
  SdkPackageListItem,
  SdkVersion,
  SimulationAppSdkSpecResponse,
} from '@/modules/sdk/types/sdk'

export function getSdkPackages(packageKind: SdkPackageKind) {
  return http.get<SdkPackageListItem[]>('/api/sdks', {
    params: {
      package_kind: packageKind,
    },
  })
}

export function getSdkPackageDetail(packageId: number) {
  return http.get<SdkPackageDetail>(`/api/sdks/${packageId}`)
}

export function createSdkAssetDownloadToken(assetId: number) {
  return http.post<{ token: string; expires_in: number }>(`/api/sdks/assets/${assetId}/download-token`)
}

export function getSdkAssetDownloadUrl(assetId: number, token: string) {
  return `/api/sdks/assets/${assetId}/download?_token=${encodeURIComponent(token)}`
}

export function getPlatformSdkTimeline() {
  return http.get<PlatformTimelineResponse>('/api/sdks/platform/timeline')
}

export function getSimulationAppSdkSpec() {
  return http.get<SimulationAppSdkSpecResponse>('/api/sdks/simulation-app/spec')
}

export function getAdminPlatformTimeline() {
  return http.get<PlatformTimelineResponse>('/api/admin/sdk/timeline')
}

export function createAdminPlatformVersion(payload: {
  version: string
  release_notes: string
  change_tags: string[]
  is_current_platform: boolean
  released_at?: string | null
}) {
  return http.post<SdkVersion>('/api/admin/sdk/timeline', payload)
}

export function updateAdminPlatformVersion(
  versionId: number,
  payload: {
    release_notes?: string
    change_tags?: string[]
    is_current_platform?: boolean
    released_at?: string | null
    is_active?: boolean
  },
) {
  return http.put<SdkVersion>(`/api/admin/sdk/timeline/${versionId}`, payload)
}

export function createAdminSdkAsset(
  versionId: number,
  payload: {
    asset_kind: string
    display_name: string
    download_url: string
    size_bytes?: number | null
  },
) {
  return http.post<SdkAsset>(`/api/admin/sdk/timeline/${versionId}/assets`, payload)
}
