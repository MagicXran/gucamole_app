export type BusinessCategory = 'simulation_resource' | 'simulation_app' | 'compute_tool'
export type RuntimeKind = 'static_h5' | 'external_web' | 'win_exe' | 'linux_bin' | 'remote_instance'
export type IntegrationTier = 'tier1_launch' | 'tier2_sdk'
export type SdkMode = 'auto' | 'disabled' | 'enabled'
export type SdkStatus = 'l1_only' | 'l2_detected' | 'l2_verified'
export type AppVisibility = 'private' | 'department' | 'public'

export type SdkDetectionResult = {
  detected: boolean
  markers: string[]
  recommended_tier: IntegrationTier
  confidence: 'high' | 'none'
  note: string
}

export type HtmlEntryInfo = {
  path: string
  title: string
  is_utility: boolean
}

export type UploadInspectResult = {
  staged_upload_token: string
  sha256: string
  size_bytes: number
  original_filename: string
  runtime_kind: RuntimeKind
  html_candidates: string[]
  html_entries?: HtmlEntryInfo[]
  real_html_count?: number
  supports_auto_hub?: boolean
  exe_candidates: string[]
  exec_candidates: string[]
  suggested_entry: string
  binary_info?: {
    format: string
    arch?: string
    bits?: number
    machine?: string
    elf_type?: string
  } | null
  needed_libraries: string[]
  sdk_detection?: SdkDetectionResult | null
}

export type UserAppRecord = {
  id: number
  app_key: string
  app_code: string
  name: string
  business_category: BusinessCategory
  runtime_kind: RuntimeKind
  integration_tier: IntegrationTier
  sdk_mode?: SdkMode
  sdk_status?: SdkStatus
  sdk_detection_source?: string
  visibility: AppVisibility
  placement_mode?: 'auto' | 'pinned_node' | 'label_match'
  target_node_id?: number | null
  required_capabilities_json?: string | string[] | null
  icon: string
  summary: string
  review_status: string
  published_version_id?: number | null
  editing_version_id?: number | null
  published_version?: string | null
  editing_version?: string | null
  editing_review_status?: string | null
  editing_reject_reason?: string | null
  published_entry_file?: string | null
  published_entry_url?: string | null
  unpublished_by?: string | null
  unpublished_reason?: string | null
  owner_user_id?: number | null
  owner_username?: string | null
  owner_display_name?: string | null
  owner_department?: string | null
  updated_at?: string | null
}

export type UserAppDraftPayload = {
  business_category: BusinessCategory
  runtime_kind: RuntimeKind
  integration_tier?: IntegrationTier
  sdk_mode?: SdkMode
  name: string
  app_code: string
  version: string
  visibility: AppVisibility
  icon: string
  summary: string
  manual_md: string
  entry_file: string
  entry_url: string
  staged_upload_token?: string | null
  form_config: Record<string, unknown>
}

export type AppVersionDiffResponse = {
  app_id: number
  published_version: Record<string, unknown> | null
  editing_version: Record<string, unknown> | null
  changes: Array<{ field: string; before: unknown; after: unknown }>
}

export type ExecutionNodeRecord = {
  id: number
  node_key: string
  display_name: string
  os_type: 'windows' | 'linux'
  arch: 'x64' | 'arm64'
  host: string
  port: number
  protocol: 'rdp' | 'docker_local' | 'docker_remote'
  rdp_template_app_id?: number | null
  runner_ready: boolean
  capabilities: string[]
  max_concurrent_sessions: number
  weight: number
  status: 'active' | 'draining' | 'offline'
  notes: string
  last_health_status: 'healthy' | 'unreachable' | 'unknown'
  last_health_message?: string | null
  last_health_check_at?: string | null
  active_userapp_sessions: number
  commercial_active_sessions: number
}
