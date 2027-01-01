import http from '@/services/http'

import type { UserAppPolicyPayload, UserAppPolicyRecord } from '@/modules/admin/types/appPolicy'

export function getAdminUserAppPolicies() {
  return http.get<UserAppPolicyRecord>('/api/admin/app-policies')
}

export function updateAdminUserAppPolicies(payload: UserAppPolicyPayload) {
  return http.put<UserAppPolicyRecord>('/api/admin/app-policies', payload)
}
