import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { PORTAL_TOKEN_KEY } from '@/constants/auth'
import { createPortalRouter } from '@/router'

vi.mock('@kitware/vtk.js/Rendering/Profiles/Geometry', () => ({}))
vi.mock('@kitware/vtk.js/Interaction/Style/InteractorStyleTrackballCamera', () => ({
  default: { newInstance: () => ({}) },
}))
vi.mock('@kitware/vtk.js/Rendering/Core/AxesActor', () => ({
  default: { newInstance: () => ({}) },
}))
vi.mock('@kitware/vtk.js/Rendering/Core/ColorTransferFunction', () => ({
  default: {
    newInstance: () => ({
      applyColorMap: vi.fn(),
      setMappingRange: vi.fn(),
      updateRange: vi.fn(),
    }),
  },
}))
vi.mock('@kitware/vtk.js/Rendering/Core/ColorTransferFunction/ColorMaps', () => ({
  default: { getPresetByName: () => null },
}))
vi.mock('@kitware/vtk.js/Rendering/Core/ScalarBarActor', () => ({
  default: { newInstance: () => ({ setScalarsToColors: vi.fn() }) },
}))
vi.mock('@kitware/vtk.js/Rendering/Core/Mapper', () => ({
  default: {
    newInstance: () => ({
      setInputData: vi.fn(),
      setScalarVisibility: vi.fn(),
      setScalarModeToUsePointFieldData: vi.fn(),
      setScalarModeToUseCellFieldData: vi.fn(),
      setColorByArrayName: vi.fn(),
      setLookupTable: vi.fn(),
    }),
  },
}))
vi.mock('@kitware/vtk.js/Rendering/Core/Actor', () => ({
  default: {
    newInstance: () => ({
      setMapper: vi.fn(),
      getMapper: () => ({ setScalarVisibility: vi.fn() }),
      getProperty: () => ({
        setRepresentation: vi.fn(),
        setEdgeVisibility: vi.fn(),
        setEdgeColor: vi.fn(),
        setOpacity: vi.fn(),
        setColor: vi.fn(),
      }),
    }),
  },
}))
vi.mock('@kitware/vtk.js/IO/XML/XMLPolyDataReader', () => ({
  default: {
    newInstance: () => ({
      parseAsArrayBuffer: vi.fn(),
      getOutputData: () => ({
        getNumberOfPoints: () => 12,
        getNumberOfCells: () => 6,
        getPointData: () => ({ getNumberOfArrays: () => 0 }),
        getCellData: () => ({ getNumberOfArrays: () => 0 }),
      }),
    }),
  },
}))
vi.mock('@kitware/vtk.js/IO/Geometry/STLReader', () => ({
  default: { newInstance: () => ({ parseAsArrayBuffer: vi.fn(), getOutputData: () => null }) },
}))
vi.mock('@kitware/vtk.js/IO/Misc/OBJReader', () => ({
  default: { newInstance: () => ({ parseAsText: vi.fn(), getOutputData: () => null }) },
}))
vi.mock('@kitware/vtk.js/Rendering/Misc/GenericRenderWindow', () => ({
  default: {
    newInstance: () => ({
      setContainer: vi.fn(),
      resize: vi.fn(),
      delete: vi.fn(),
      getRenderer: () => ({
        setBackground: vi.fn(),
        addActor: vi.fn(),
        removeActor: vi.fn(),
        resetCamera: vi.fn(),
      }),
      getRenderWindow: () => ({ render: vi.fn() }),
      getInteractor: () => ({ setInteractorStyle: vi.fn() }),
    }),
  },
}))

const { default: ViewerView } = await import('@/modules/viewer/views/ViewerView.vue')

describe('ViewerView', () => {
  beforeEach(() => {
    localStorage.clear()
    vi.restoreAllMocks()
  })

  it('redirects to /login when portal_token is missing', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const router = createPortalRouter(createMemoryHistory())
    await router.push('/viewer')
    await router.isReady()

    mount(ViewerView, {
      global: { plugins: [pinia, router] },
    })
    await flushPromises()

    expect(router.currentRoute.value.path).toBe('/login')
  })

  it('loads dataset list and auto-opens VTU query path via preview endpoint', async () => {
    localStorage.setItem(PORTAL_TOKEN_KEY, 'token-abc')
    const fetchMock = vi.fn(async (url: string) => {
      if (url.startsWith('/api/datasets?path=run1')) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            path: 'run1',
            items: [
              { name: 'mesh.vtu', path: 'run1/mesh.vtu', is_dir: false, size_human: '1 KB', extension: '.vtu' },
            ],
          }),
        }
      }
      if (url.startsWith('/api/datasets/preview?path=')) {
        return {
          ok: true,
          status: 200,
          json: async () => ({ path: 'Output/run1/mesh.preview.vtp' }),
        }
      }
      if (url.startsWith('/api/datasets/file?path=')) {
        return {
          ok: true,
          status: 200,
          arrayBuffer: async () => new ArrayBuffer(8),
        }
      }
      return { ok: false, status: 404, json: async () => ({}) }
    })
    vi.stubGlobal('fetch', fetchMock)

    const pinia = createPinia()
    setActivePinia(pinia)
    const router = createPortalRouter(createMemoryHistory())
    await router.push('/viewer?path=Output/run1/mesh.vtu')
    await router.isReady()

    const wrapper = mount(ViewerView, {
      global: { plugins: [pinia, router] },
    })
    await flushPromises()

    expect(wrapper.get('[data-testid="viewer-dataset-path"]').text()).toBe('Output/run1')
    expect(wrapper.get('[data-testid="viewer-model-info"]').text()).toContain('mesh.vtu')
    expect(wrapper.get('[data-testid="viewer-status-bar"]').text()).toContain('12')
    wrapper.unmount()
  })
})
