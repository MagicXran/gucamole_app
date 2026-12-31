import { describe, expect, it } from 'vitest'

import {
  baseName,
  buildDatasetFileCandidates,
  buildDatasetListUrl,
  buildDatasetPreviewUrl,
  extractDatasetItems,
  normalizeViewerPath,
  parentPath,
} from '@/modules/viewer/services/datasetApi'

describe('viewer datasetApi', () => {
  it('normalizes Output prefix and slashes', () => {
    expect(normalizeViewerPath('Output')).toBe('')
    expect(normalizeViewerPath('Output/case1/mesh.vtu')).toBe('case1/mesh.vtu')
    expect(normalizeViewerPath('\\output\\sub\\demo.vtp')).toBe('sub/demo.vtp')
    expect(parentPath('Output/case1/sub/mesh.vtu')).toBe('case1/sub')
    expect(baseName('Output/case1/mesh.vtu')).toBe('mesh.vtu')
  })

  it('builds dataset list, preview, and file candidate URLs', () => {
    expect(buildDatasetListUrl('')).toBe('/api/datasets')
    expect(buildDatasetListUrl('case 1/sub')).toBe('/api/datasets?path=case%201%2Fsub')
    expect(buildDatasetPreviewUrl('Output/case 1/mesh.vtu')).toBe('/api/datasets/preview?path=case%201%2Fmesh.vtu')
    expect(buildDatasetFileCandidates('Output/case 1/mesh.vtp')).toEqual([
      '/api/datasets/file?path=case%201%2Fmesh.vtp',
      '/api/datasets/case%201/mesh.vtp',
    ])
  })

  it('extracts directories and supported 3D extensions while ignoring unsupported files', () => {
    const result = extractDatasetItems({
      path: 'Output/run1',
      items: [
        { name: 'nested', path: 'Output/run1/nested', is_dir: true },
        { name: 'mesh.vtu', path: 'Output/run1/mesh.vtu', is_dir: false, size_human: '2.1 MB', extension: '.vtu' },
        { name: 'model.stl', path: 'Output/run1/model.stl', is_dir: false, size_human: '1.0 MB', extension: '.STL' },
        { name: 'notes.txt', path: 'Output/run1/notes.txt', is_dir: false, size_human: '12 B', extension: '.txt' },
      ],
    })

    expect(result.path).toBe('run1')
    expect(result.items.map((item) => item.name)).toEqual(['nested', 'mesh.vtu', 'model.stl'])
  })

  it('handles legacy flat array payload with filename entries', () => {
    const result = extractDatasetItems([
      { filename: 'demo.vtp', size_human: '500 KB', extension: '.vtp' },
      { filename: 'ignore.png', size_human: '10 KB', extension: '.png' },
    ])

    expect(result.path).toBe('')
    expect(result.items).toEqual([
      { name: 'demo.vtp', path: 'demo.vtp', is_dir: false, size_human: '500 KB', extension: '.vtp' },
    ])
  })
})
