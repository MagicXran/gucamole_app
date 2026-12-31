const VIEWER_SUPPORTED_EXTENSIONS = new Set(['.vtp', '.vtu', '.stl', '.obj'])

export type ViewerDatasetItem = {
  name: string
  path: string
  is_dir: boolean
  size_human: string
  extension: string
}

export type ViewerDatasetListResult = {
  path: string
  items: ViewerDatasetItem[]
}

export function normalizeViewerPath(inputPath: string | null | undefined): string {
  const path = String(inputPath || '').replace(/\\/g, '/').replace(/^\/+|\/+$/g, '')
  if (path.toLowerCase() === 'output') {
    return ''
  }
  if (path.toLowerCase().startsWith('output/')) {
    return path.slice(7)
  }
  return path
}

export function parentPath(path: string): string {
  const parts = normalizeViewerPath(path).split('/').filter(Boolean)
  parts.pop()
  return parts.join('/')
}

export function baseName(path: string): string {
  const parts = normalizeViewerPath(path).split('/')
  return parts[parts.length - 1] || ''
}

export function buildDatasetListUrl(path: string): string {
  const normalizedPath = normalizeViewerPath(path)
  if (!normalizedPath) {
    return '/api/datasets'
  }
  return `/api/datasets?path=${encodeURIComponent(normalizedPath)}`
}

export function buildDatasetPreviewUrl(path: string): string {
  const normalizedPath = normalizeViewerPath(path)
  return `/api/datasets/preview?path=${encodeURIComponent(normalizedPath)}`
}

export function buildDatasetFileCandidates(path: string): string[] {
  const normalizedPath = normalizeViewerPath(path)
  const encodedPath = encodeURIComponent(normalizedPath)
  const legacyPath = normalizedPath
    .split('/')
    .filter(Boolean)
    .map(encodeURIComponent)
    .join('/')

  return [
    `/api/datasets/file?path=${encodedPath}`,
    `/api/datasets/${legacyPath}`,
  ]
}

function normalizeItem(item: unknown): ViewerDatasetItem | null {
  if (!item || typeof item !== 'object') {
    return null
  }
  const raw = item as Record<string, unknown>

  if (Object.prototype.hasOwnProperty.call(raw, 'filename')) {
    const filename = String(raw.filename || '')
    return {
      name: filename,
      path: normalizeViewerPath(filename),
      is_dir: false,
      size_human: String(raw.size_human || ''),
      extension: String(raw.extension || '').toLowerCase(),
    }
  }

  const itemPath = String(raw.path || raw.name || '')
  return {
    name: String(raw.name || baseName(itemPath)),
    path: normalizeViewerPath(itemPath),
    is_dir: Boolean(raw.is_dir),
    size_human: String(raw.size_human || ''),
    extension: String(raw.extension || '').toLowerCase(),
  }
}

function isRenderableItem(item: ViewerDatasetItem | null): item is ViewerDatasetItem {
  if (!item) {
    return false
  }
  if (item.is_dir) {
    return true
  }
  return VIEWER_SUPPORTED_EXTENSIONS.has(item.extension)
}

export function extractDatasetItems(payload: unknown): ViewerDatasetListResult {
  let path = ''
  let rawItems: unknown[] = []

  if (Array.isArray(payload)) {
    rawItems = payload
  } else if (payload && typeof payload === 'object') {
    const obj = payload as Record<string, unknown>
    path = normalizeViewerPath(typeof obj.path === 'string' ? obj.path : '')
    rawItems = Array.isArray(obj.items) ? obj.items : []
  }

  return {
    path,
    items: rawItems.map(normalizeItem).filter(isRenderableItem),
  }
}
