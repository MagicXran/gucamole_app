export type DuplicateNameScope = 'global' | 'category'
export type VersionCoexistenceMode = 'single_replace' | 'strict_overwrite' | 'multi_active'

export type UserAppPolicyPayload = {
  disallow_duplicate_name: boolean
  duplicate_name_scope: DuplicateNameScope
  disallow_duplicate_artifact: boolean
  version_coexistence_mode: VersionCoexistenceMode
  auto_purge_superseded_packages: boolean
  private_h5_auto_publish: boolean
}

export type UserAppPolicyRecord = UserAppPolicyPayload & {
  updated_by?: string | null
  updated_at?: string | null
}
