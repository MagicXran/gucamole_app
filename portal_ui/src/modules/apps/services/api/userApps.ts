import http from '@/services/http'

import type {
  AppVersionDiffResponse,
  BusinessCategory,
  ExecutionNodeRecord,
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

export interface UploadProgressState {
  phase: 'uploading' | 'inspecting' | 'instant_hit'
  loaded: number
  total: number
  percent: number
  speedBytesPerSec: number
  etaSeconds: number | null
  resumed: boolean
}

export interface UploadInspectOptions {
  onProgress?: (state: UploadProgressState) => void
  signal?: AbortSignal
  chunkThresholdBytes?: number
}

const DEFAULT_CHUNK_THRESHOLD_BYTES = 4 * 1024 * 1024
const CHUNK_RETRY_LIMIT = 3

function fnv1aHex(bytes: Uint8Array, seed: number): string {
  let hash = seed >>> 0
  for (let i = 0; i < bytes.length; i += 1) {
    hash ^= bytes[i]
    hash = Math.imul(hash, 0x01000193) >>> 0
  }
  return hash.toString(16).padStart(8, '0')
}

async function readSliceBytes(file: File, start: number, end: number): Promise<Uint8Array> {
  const slice = file.slice(start, end)
  if (typeof slice.arrayBuffer === 'function') {
    return new Uint8Array(await slice.arrayBuffer())
  }
  if (typeof FileReader !== 'undefined') {
    return await new Promise<Uint8Array>((resolve) => {
      const reader = new FileReader()
      reader.onload = () => {
        resolve(reader.result instanceof ArrayBuffer ? new Uint8Array(reader.result) : new Uint8Array(0))
      }
      reader.onerror = () => resolve(new Uint8Array(0))
      reader.readAsArrayBuffer(slice)
    })
  }
  return new Uint8Array(0)
}

export async function precheckPackageFileLocally(runtimeKind: RuntimeKind, file: File): Promise<string | null> {
  const lower = file.name.toLowerCase()
  if (runtimeKind === 'static_h5' && !lower.endsWith('.zip')) {
    return '纯前端 H5 应用请上传 .zip 压缩包'
  }
  if (runtimeKind === 'win_exe' && !lower.endsWith('.exe') && !lower.endsWith('.zip')) {
    return 'Windows 应用请上传 .exe 单文件或 .zip 便携目录包'
  }
  if (file.size < 64) {
    return null
  }
  const head = await readSliceBytes(file, 0, Math.min(4096, file.size))
  if (head.length < 4) {
    return null
  }
  const isZipMagic =
    head[0] === 0x50 &&
    head[1] === 0x4b &&
    ((head[2] === 0x03 && head[3] === 0x04) || (head[2] === 0x05 && head[3] === 0x06))

  if (runtimeKind === 'static_h5') {
    if (!isZipMagic) {
      return '文件不是有效的 ZIP 压缩包（客户端预检已拦截，无需等待上传）'
    }
    return null
  }
  if (runtimeKind === 'win_exe') {
    if (lower.endsWith('.zip')) {
      return isZipMagic ? null : '文件不是有效的 ZIP 压缩包（客户端预检已拦截，无需等待上传）'
    }
    if (head[0] !== 0x4d || head[1] !== 0x5a || head.length < 64) {
      return '文件缺少有效的 Windows PE（MZ）头（客户端预检已拦截，无需等待上传）'
    }
    const view = new DataView(head.buffer, head.byteOffset, head.byteLength)
    const peOff = view.getUint32(0x3c, true)
    if (
      peOff + 4 <= head.length &&
      !(head[peOff] === 0x50 && head[peOff + 1] === 0x45 && head[peOff + 2] === 0x00 && head[peOff + 3] === 0x00)
    ) {
      return '文件缺少有效的 PE\\0\\0 签名（客户端预检已拦截，无需等待上传）'
    }
    return null
  }
  if (runtimeKind === 'linux_bin') {
    if (lower.endsWith('.tar.gz') || lower.endsWith('.tgz')) {
      if (!(head[0] === 0x1f && head[1] === 0x8b)) {
        return '文件不是有效的 .tar.gz 压缩包（客户端预检已拦截）'
      }
      return null
    }
    if (!(head[0] === 0x7f && head[1] === 0x45 && head[2] === 0x4c && head[3] === 0x46)) {
      return '文件缺少有效的 Linux ELF 魔数头（客户端预检已拦截）'
    }
  }
  return null
}

async function computeFastFileFingerprint(file: File): Promise<string> {
  const sampleSize = 65536
  const head = await readSliceBytes(file, 0, Math.min(sampleSize, file.size))
  const midStart = file.size > sampleSize * 2 ? Math.floor(file.size / 2 - sampleSize / 2) : 0
  const mid = file.size > sampleSize * 2 ? await readSliceBytes(file, midStart, midStart + sampleSize) : new Uint8Array(0)
  const tailStart = Math.max(0, file.size - sampleSize)
  const tail = await readSliceBytes(file, tailStart, file.size)
  return [
    file.size.toString(16),
    Math.floor(file.lastModified || 0).toString(16),
    fnv1aHex(head, 0x811c9dc5),
    fnv1aHex(mid, 0x9e3779b1),
    fnv1aHex(tail, 0x85ebca6b),
  ].join('-')
}

function isAbortError(error: unknown): boolean {
  if (!error || typeof error !== 'object') return false
  const err = error as { name?: string; code?: string }
  return err.name === 'CanceledError' || err.name === 'AbortError' || err.code === 'ERR_CANCELED'
}

export async function uploadAndInspectPackage(
  runtimeKind: RuntimeKind,
  file: File,
  options?: UploadInspectOptions,
): Promise<{ data: UploadInspectResult & { instant_hit?: boolean } }> {
  const threshold = options?.chunkThresholdBytes ?? DEFAULT_CHUNK_THRESHOLD_BYTES
  const onProgress = options?.onProgress
  const signal = options?.signal

  if (file.size <= threshold) {
    const startedAt = Date.now()
    const formData = new FormData()
    formData.append('runtime_kind', runtimeKind)
    formData.append('file', file)
    return http.post<UploadInspectResult>('/api/user-apps/upload-inspect', formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
      signal,
      onUploadProgress: (evt) => {
        if (!onProgress) return
        const total = evt.total || file.size || 1
        const loaded = Math.min(total, evt.loaded || 0)
        const elapsedSec = Math.max(0.1, (Date.now() - startedAt) / 1000)
        const speed = loaded / elapsedSec
        const percent = Math.min(100, Math.round((loaded / total) * 100))
        const remaining = Math.max(0, total - loaded)
        onProgress({
          phase: loaded >= total ? 'inspecting' : 'uploading',
          loaded,
          total,
          percent,
          speedBytesPerSec: speed,
          etaSeconds: speed > 0 ? Math.ceil(remaining / speed) : null,
          resumed: false,
        })
      },
    })
  }

  const fingerprint = await computeFastFileFingerprint(file)
  const initRes = await http.post<{
    upload_id: string
    offset: number
    chunk_size: number
    already_complete: boolean
    staged_upload_token?: string | null
    inspect_result?: UploadInspectResult | null
  }>(
    '/api/user-apps/upload/init',
    {
      runtime_kind: runtimeKind,
      filename: file.name,
      size_bytes: file.size,
      fast_fingerprint: fingerprint,
    },
    { signal },
  )

  const { upload_id: uploadId, chunk_size: chunkSize, already_complete: alreadyComplete } = initRes.data
  if (alreadyComplete && initRes.data.staged_upload_token && initRes.data.inspect_result) {
    onProgress?.({
      phase: 'instant_hit',
      loaded: file.size,
      total: file.size,
      percent: 100,
      speedBytesPerSec: 0,
      etaSeconds: 0,
      resumed: true,
    })
    return {
      data: {
        ...initRes.data.inspect_result,
        staged_upload_token: initRes.data.staged_upload_token,
        instant_hit: true,
      },
    }
  }

  let offset = initRes.data.offset || 0
  const resumed = offset > 0
  const startOffset = offset
  const startedAt = Date.now()

  onProgress?.({
    phase: offset >= file.size ? 'inspecting' : 'uploading',
    loaded: offset,
    total: file.size,
    percent: Math.min(100, Math.round((offset / file.size) * 100)),
    speedBytesPerSec: 0,
    etaSeconds: null,
    resumed,
  })

  try {
    while (offset < file.size) {
      if (signal?.aborted) {
        throw new DOMException('Upload cancelled', 'AbortError')
      }
      const end = Math.min(file.size, offset + chunkSize)
      const blob = file.slice(offset, end)
      let attempt = 0
      while (true) {
        attempt += 1
        try {
          const chunkForm = new FormData()
          chunkForm.append('upload_id', uploadId)
          chunkForm.append('offset', String(offset))
          chunkForm.append('chunk', blob, file.name)
          const chunkRes = await http.post<{ upload_id: string; offset: number; complete: boolean }>(
            '/api/user-apps/upload/chunk',
            chunkForm,
            {
              headers: { 'Content-Type': 'multipart/form-data' },
              signal,
              onUploadProgress: (evt) => {
                if (!onProgress) return
                const inFlight = Math.min(end - offset, evt.loaded || 0)
                const loadedNow = Math.min(file.size, offset + inFlight)
                const transferred = Math.max(0, loadedNow - startOffset)
                const elapsedSec = Math.max(0.15, (Date.now() - startedAt) / 1000)
                const speed = transferred / elapsedSec
                const remaining = Math.max(0, file.size - loadedNow)
                onProgress({
                  phase: 'uploading',
                  loaded: loadedNow,
                  total: file.size,
                  percent: Math.min(99, Math.round((loadedNow / file.size) * 100)),
                  speedBytesPerSec: speed,
                  etaSeconds: speed > 0 ? Math.ceil(remaining / speed) : null,
                  resumed,
                })
              },
            },
          )
          offset = chunkRes.data.offset
          break
        } catch (err) {
          if (isAbortError(err)) {
            throw err
          }
          const resp = (err as { response?: { status?: number; data?: { detail?: { expected_offset?: number } } } }).response
          if (resp?.status === 409 && typeof resp.data?.detail?.expected_offset === 'number') {
            offset = resp.data.detail.expected_offset
            break
          }
          if (attempt >= CHUNK_RETRY_LIMIT) {
            throw err
          }
          await new Promise((resolve) => setTimeout(resolve, attempt * 600))
        }
      }
    }

    onProgress?.({
      phase: 'inspecting',
      loaded: file.size,
      total: file.size,
      percent: 100,
      speedBytesPerSec: 0,
      etaSeconds: 0,
      resumed,
    })

    const completeRes = await http.post<UploadInspectResult>(
      '/api/user-apps/upload/complete',
      { upload_id: uploadId },
      { signal },
    )
    return {
      data: {
        ...completeRes.data,
        instant_hit: alreadyComplete,
      },
    }
  } catch (err) {
    if (isAbortError(err)) {
      void http.delete(`/api/user-apps/upload/${uploadId}`).catch(() => undefined)
    }
    throw err
  }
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
    ui_mode?: string
    integration_tier: string
    runner_alias?: string
    rds_host?: string
    node_id?: number | null
    node_key?: string | null
    node_name?: string | null
    schedule_reason?: string | null
    task_id?: string | null
    sdk_endpoint?: string | null
    quota?: { cpu_cores: number; memory_mb: number; pids_limit: number }
  }>(`/api/user-apps/${appId}/launch`)
}

export function listExecutionNodes(osType?: string) {
  return http.get<{ items: ExecutionNodeRecord[] }>('/api/admin/execution-nodes', {
    params: osType ? { os_type: osType } : undefined,
  })
}

export function createExecutionNode(payload: {
  node_key: string
  display_name: string
  os_type: 'windows' | 'linux'
  arch: 'x64' | 'arm64'
  host: string
  port: number
  protocol: 'rdp' | 'docker_local' | 'docker_remote'
  runner_ready: boolean
  capabilities: string[]
  max_concurrent_sessions: number
  weight: number
  status: 'active' | 'draining' | 'offline'
  notes: string
}) {
  return http.post<{ node: ExecutionNodeRecord }>('/api/admin/execution-nodes', payload)
}

export function updateExecutionNode(
  nodeId: number,
  payload: Partial<{
    display_name: string
    host: string
    port: number
    runner_ready: boolean
    capabilities: string[]
    max_concurrent_sessions: number
    weight: number
    status: 'active' | 'draining' | 'offline'
    notes: string
  }>,
) {
  return http.put<{ node: ExecutionNodeRecord }>(`/api/admin/execution-nodes/${nodeId}`, payload)
}

export function probeExecutionNode(nodeId: number) {
  return http.post<{ node: ExecutionNodeRecord }>(`/api/admin/execution-nodes/${nodeId}/probe`)
}

export function updateAdminUserAppPlacement(
  appId: number,
  payload: {
    placement_mode: 'auto' | 'pinned_node' | 'label_match'
    target_node_id?: number | null
    required_capabilities?: string[]
  },
) {
  return http.put<{ app: UserAppRecord }>(`/api/admin/user-apps/${appId}/placement`, payload)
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
  return http.post<{
    client_id: string
    client_secret: string
    sdk_status?: string
    sdk_detection_source?: string
  }>(`/api/user-apps/${appId}/credentials/rotate`)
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
