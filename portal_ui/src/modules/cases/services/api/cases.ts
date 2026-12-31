import http from '@/services/http'

import type { CaseDetail, CaseListItem, CaseTransferResponse } from '@/modules/cases/types/cases'

export function getCaseList() {
  return http.get<CaseListItem[]>('/api/cases')
}

export function getCaseDetail(caseId: number) {
  return http.get<CaseDetail>(`/api/cases/${caseId}`)
}

export function transferCase(caseId: number) {
  return http.post<CaseTransferResponse>(`/api/cases/${caseId}/transfer`)
}

export function publishCaseFromWorkspace(payload: {
  source_path: string
  title: string
  summary?: string
  app_id?: number | null
}) {
  return http.post<{ case_uid: string; archive_path: string; asset_count: number }>('/api/cases/from-workspace', payload)
}
