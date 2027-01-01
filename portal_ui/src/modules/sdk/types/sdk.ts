export type SdkPackageKind = 'cloud_platform' | 'simulation_app'

export type SdkPackageListItem = {
  id: number
  package_kind: SdkPackageKind
  name: string
  summary: string
  homepage_url: string
}

export type SdkAsset = {
  id: number
  version_id: number
  asset_kind: string
  display_name: string
  download_url: string
  size_bytes?: number | null
  sort_order: number
}

export type SdkVersion = {
  id: number
  package_id: number
  version: string
  release_notes: string
  change_tags?: string[]
  is_current_platform?: boolean
  is_active?: boolean
  released_at?: string | null
  assets: SdkAsset[]
}

export type SdkPackageDetail = SdkPackageListItem & {
  versions: SdkVersion[]
}

export type PlatformTimelineResponse = {
  package_id: number | null
  package_name: string
  current_version: string
  items: SdkVersion[]
}

export type AppSdkRuntimeSpec = {
  runtime_kind: string
  title: string
  upload_formats: string[]
  l1_summary: string
  l2_summary: string
  security_note: string
}

export type AppSdkEndpointSpec = {
  method: string
  path: string
  purpose: string
  request_example: string
  response_example: string
}

export type AppSdkEnvVarSpec = {
  name: string
  description: string
}

export type AppSdkErrorCodeSpec = {
  code: string
  http: number
  meaning: string
}

export type SimulationAppSdkSpecResponse = {
  spec_version: string
  updated_at: string
  runtime_matrix: AppSdkRuntimeSpec[]
  lifecycle_endpoints: AppSdkEndpointSpec[]
  local_env_vars: AppSdkEnvVarSpec[]
  error_codes: AppSdkErrorCodeSpec[]
}
