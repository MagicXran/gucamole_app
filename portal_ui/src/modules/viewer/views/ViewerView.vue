<template>
  <div class="viewer-layout">
    <aside class="viewer-sidebar">
      <div class="viewer-sidebar__header">
        <div class="viewer-sidebar__title">3D 仿真查看器</div>
        <div class="viewer-sidebar__subtitle">WebGL 数据驱动渲染</div>
        <RouterLink to="/my/workspace" class="viewer-back-link" data-testid="viewer-back-link">
          &larr; 返回用户空间
        </RouterLink>
      </div>

      <div class="viewer-sidebar__section">
        <div class="viewer-sidebar__section-title">数据集</div>
        <div class="viewer-dataset-path" data-testid="viewer-dataset-path">Output/{{ currentBrowsePath }}</div>
        <div v-if="listLoading" class="viewer-muted">{{ listStatusText }}</div>
        <div v-else-if="listError" class="viewer-muted">{{ listError }}</div>
        <div v-else-if="datasets.length === 0" class="viewer-dataset-empty" data-testid="viewer-dataset-empty">
          暂无数据文件<br />
          <span>请将 .vtp / .vtu / .stl / .obj 文件放入用户空间的 Output/ 目录（.vtu 会由服务端自动转换预览）</span>
        </div>
        <ul v-else class="viewer-dataset-list" data-testid="viewer-dataset-list">
          <li
            v-if="currentBrowsePath"
            class="viewer-dataset-item"
            data-testid="viewer-parent-dir"
            @click="loadDatasetList(parentPath(currentBrowsePath))"
          >
            <span class="viewer-dataset-item__name viewer-dataset-item__name--dir">..</span>
          </li>
          <li
            v-for="ds in datasets"
            :key="ds.path"
            class="viewer-dataset-item"
            :class="{ 'viewer-dataset-item--active': activeDatasetPath === ds.path }"
            :data-path="ds.path"
            @click="ds.is_dir ? loadDatasetList(ds.path) : loadDataset(ds.path, ds.size_human)"
          >
            <span
              class="viewer-dataset-item__name"
              :class="{ 'viewer-dataset-item__name--dir': ds.is_dir }"
            >
              {{ ds.name }}
            </span>
            <span v-if="!ds.is_dir && ds.size_human" class="viewer-dataset-item__size">{{ ds.size_human }}</span>
          </li>
        </ul>
      </div>

      <div class="viewer-sidebar__section">
        <div class="viewer-sidebar__section-title">显示设置</div>

        <div class="viewer-control-group">
          <label for="viewer-color-preset">色表 (Color Map)</label>
          <select id="viewer-color-preset" v-model="colorPreset" @change="applyScalarField">
            <option value="erdc_rainbow_bright">Rainbow</option>
            <option value="Cool to Warm">Cool to Warm</option>
            <option value="Viridis (matplotlib)">Viridis</option>
            <option value="jet">Jet</option>
            <option value="Grayscale">Grayscale</option>
          </select>
        </div>

        <div class="viewer-control-group">
          <label for="viewer-scalar-select">标量场</label>
          <select id="viewer-scalar-select" v-model="selectedScalar" @change="applyScalarField">
            <option value="">无 (纯几何)</option>
            <option v-for="field in scalarFields" :key="field.value" :value="field.value">
              {{ field.label }}
            </option>
          </select>
        </div>

        <div class="viewer-control-group">
          <label for="viewer-representation">表现模式</label>
          <select id="viewer-representation" v-model="representation" @change="applyRepresentation">
            <option value="2">Surface</option>
            <option value="1">Wireframe</option>
            <option value="0">Points</option>
            <option value="3">Surface + Edges</option>
          </select>
        </div>

        <div class="viewer-control-group">
          <label for="viewer-opacity-range">不透明度 ({{ opacity.toFixed(2) }})</label>
          <input
            id="viewer-opacity-range"
            v-model.number="opacity"
            type="range"
            min="0.1"
            max="1.0"
            step="0.05"
            @input="applyOpacity"
          />
        </div>

        <label class="viewer-checkbox-row">
          <input v-model="showAxes" type="checkbox" @change="applyAxes" />
          显示坐标轴
        </label>
      </div>

      <div class="viewer-sidebar__section">
        <div class="viewer-sidebar__section-title">操作</div>
        <button type="button" class="viewer-btn" data-testid="viewer-reset-camera" @click="resetCamera">
          重置视角
        </button>
      </div>

      <div class="viewer-sidebar__section">
        <div class="viewer-sidebar__section-title">模型信息</div>
        <div class="viewer-model-info" data-testid="viewer-model-info">
          <template v-if="modelMeta">
            <strong>{{ modelMeta.name }}</strong><br />
            顶点: {{ modelMeta.points.toLocaleString() }}<br />
            单元: {{ modelMeta.cells.toLocaleString() }}<br />
            下载: {{ modelMeta.downloadTime }}s<br />
            大小: {{ modelMeta.sizeHuman }}
          </template>
          <template v-else>未加载模型</template>
        </div>
      </div>
    </aside>

    <div ref="renderAreaRef" class="viewer-render-area" data-testid="viewer-render-area">
      <div v-if="!modelMeta && !loadingModel" class="viewer-overlay" data-testid="viewer-welcome">
        <div class="viewer-welcome">
          <div class="viewer-welcome__title">选择数据集开始查看</div>
          <div class="viewer-welcome__desc">支持 VTP / VTU / STL / OBJ 在线预览（VTU 为服务端转换）</div>
        </div>
      </div>

      <div v-if="loadingModel" class="viewer-overlay" data-testid="viewer-loading">
        <div class="viewer-spinner" />
        <div class="viewer-overlay__text">{{ loadingText }}</div>
      </div>

      <div v-if="errorToast" class="viewer-error-toast" role="alert" data-testid="viewer-error-toast">
        {{ errorToast }}
      </div>

      <div v-if="modelMeta" class="viewer-status-bar" data-testid="viewer-status-bar">
        <div class="viewer-status-bar__item">
          FPS: <span class="viewer-status-bar__value">{{ fpsValue }}</span>
        </div>
        <div class="viewer-status-bar__item">
          顶点: <span class="viewer-status-bar__value">{{ modelMeta.points.toLocaleString() }}</span>
        </div>
        <div class="viewer-status-bar__item">
          面片: <span class="viewer-status-bar__value">{{ modelMeta.cells.toLocaleString() }}</span>
        </div>
        <div class="viewer-status-bar__item">
          大小: <span class="viewer-status-bar__value">{{ modelMeta.sizeHuman }}</span>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import '@kitware/vtk.js/Rendering/Profiles/Geometry'
import vtkInteractorStyleTrackballCamera from '@kitware/vtk.js/Interaction/Style/InteractorStyleTrackballCamera'
import vtkSTLReader from '@kitware/vtk.js/IO/Geometry/STLReader'
import vtkOBJReader from '@kitware/vtk.js/IO/Misc/OBJReader'
import vtkXMLPolyDataReader from '@kitware/vtk.js/IO/XML/XMLPolyDataReader'
import vtkActor from '@kitware/vtk.js/Rendering/Core/Actor'
import vtkAxesActor from '@kitware/vtk.js/Rendering/Core/AxesActor'
import vtkColorTransferFunction from '@kitware/vtk.js/Rendering/Core/ColorTransferFunction'
import vtkColorMaps from '@kitware/vtk.js/Rendering/Core/ColorTransferFunction/ColorMaps'
import vtkMapper from '@kitware/vtk.js/Rendering/Core/Mapper'
import vtkScalarBarActor from '@kitware/vtk.js/Rendering/Core/ScalarBarActor'
import vtkGenericRenderWindow from '@kitware/vtk.js/Rendering/Misc/GenericRenderWindow'
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'

import { PORTAL_TOKEN_KEY } from '@/constants/auth'
import {
  baseName,
  buildDatasetFileCandidates,
  buildDatasetListUrl,
  buildDatasetPreviewUrl,
  extractDatasetItems,
  normalizeViewerPath,
  parentPath,
  type ViewerDatasetItem,
} from '@/modules/viewer/services/datasetApi'
import { useSessionStore } from '@/stores/session'

type ScalarOption = {
  value: string
  label: string
}

type ModelMeta = {
  name: string
  points: number
  cells: number
  downloadTime: string
  sizeHuman: string
}

const route = useRoute()
const router = useRouter()
const sessionStore = useSessionStore()

const renderAreaRef = ref<HTMLElement | null>(null)
const currentBrowsePath = ref('')
const activeDatasetPath = ref('')
const datasets = ref<ViewerDatasetItem[]>([])
const listLoading = ref(true)
const listStatusText = ref('加载中...')
const listError = ref('')

const colorPreset = ref('Cool to Warm')
const selectedScalar = ref('')
const scalarFields = ref<ScalarOption[]>([])
const representation = ref('2')
const opacity = ref(1.0)
const showAxes = ref(true)

const loadingModel = ref(false)
const loadingText = ref('加载中...')
const errorToast = ref('')
const fpsValue = ref('--')
const modelMeta = ref<ModelMeta | null>(null)

let pendingOpenPath = ''
let grw: any = null
let renderer: any = null
let renderWindow: any = null
let currentActor: any = null
let scalarBarActor: any = null
let axesActor: any = null
let currentPolyData: any = null
let fpsRafId = 0
let fpsFrames = 0
let fpsLastTime = performance.now()
let errorTimer = 0

function authHeaders(): HeadersInit {
  const token = localStorage.getItem(PORTAL_TOKEN_KEY) || ''
  return token ? { Authorization: `Bearer ${token}` } : {}
}

async function handleUnauthorized() {
  sessionStore.clearSession()
  await router.replace({
    path: '/login',
    query: { redirect: route.fullPath },
  })
}

function showError(message: string) {
  errorToast.value = message
  window.clearTimeout(errorTimer)
  errorTimer = window.setTimeout(() => {
    errorToast.value = ''
  }, 5000)
}

function onWindowResize() {
  if (grw && renderWindow) {
    grw.resize()
    renderWindow.render()
  }
}

function startFPSCounter() {
  fpsFrames = 0
  fpsLastTime = performance.now()
  const tick = () => {
    fpsFrames += 1
    const now = performance.now()
    if (now - fpsLastTime >= 1000) {
      fpsValue.value = String(fpsFrames)
      fpsFrames = 0
      fpsLastTime = now
    }
    fpsRafId = window.requestAnimationFrame(tick)
  }
  fpsRafId = window.requestAnimationFrame(tick)
}

function initVTK() {
  if (!renderAreaRef.value) {
    return
  }
  grw = vtkGenericRenderWindow.newInstance()
  grw.setContainer(renderAreaRef.value)
  grw.resize()

  renderer = grw.getRenderer()
  renderWindow = grw.getRenderWindow()
  grw.getInteractor().setInteractorStyle(vtkInteractorStyleTrackballCamera.newInstance())
  renderer.setBackground(0.05, 0.07, 0.09)

  window.addEventListener('resize', onWindowResize)
  startFPSCounter()
}

function applyAxes() {
  if (!renderer || !renderWindow) {
    return
  }
  if (showAxes.value) {
    if (!axesActor) {
      axesActor = vtkAxesActor.newInstance()
    }
    renderer.addActor(axesActor)
  } else if (axesActor) {
    renderer.removeActor(axesActor)
  }
  renderWindow.render()
}

function resetCamera() {
  if (renderer && renderWindow) {
    renderer.resetCamera()
    renderWindow.render()
  }
}

function applyRepresentation() {
  if (!currentActor || !renderWindow) {
    return
  }
  const value = Number.parseInt(representation.value, 10)
  const prop = currentActor.getProperty()
  if (value === 3) {
    prop.setRepresentation(2)
    prop.setEdgeVisibility(true)
    prop.setEdgeColor(0.2, 0.2, 0.3)
  } else {
    prop.setRepresentation(value)
    prop.setEdgeVisibility(false)
  }
  renderWindow.render()
}

function applyOpacity() {
  if (!currentActor || !renderWindow) {
    return
  }
  currentActor.getProperty().setOpacity(opacity.value)
  renderWindow.render()
}

function populateScalarFields(polyData: any) {
  const options: ScalarOption[] = []
  const pointData = polyData.getPointData ? polyData.getPointData() : null
  if (pointData) {
    for (let i = 0; i < pointData.getNumberOfArrays(); i += 1) {
      const arr = pointData.getArrayByIndex(i)
      if (arr && arr.getNumberOfComponents() === 1) {
        options.push({
          value: `point:${arr.getName()}`,
          label: `${arr.getName()} (点)`,
        })
      }
    }
  }

  const cellData = polyData.getCellData ? polyData.getCellData() : null
  if (cellData) {
    for (let i = 0; i < cellData.getNumberOfArrays(); i += 1) {
      const arr = cellData.getArrayByIndex(i)
      if (arr && arr.getNumberOfComponents() === 1) {
        options.push({
          value: `cell:${arr.getName()}`,
          label: `${arr.getName()} (单元)`,
        })
      }
    }
  }

  scalarFields.value = options
  selectedScalar.value = ''
}

function applyScalarField() {
  if (!currentActor || !currentPolyData || !renderer || !renderWindow) {
    return
  }
  const mapper = currentActor.getMapper()

  if (scalarBarActor) {
    renderer.removeActor(scalarBarActor)
    scalarBarActor = null
  }

  if (!selectedScalar.value) {
    mapper.setScalarVisibility(false)
    currentActor.getProperty().setColor(0.8, 0.8, 0.9)
    renderWindow.render()
    return
  }

  const [location, arrayName] = selectedScalar.value.split(':')
  let dataArray: any
  if (location === 'point') {
    mapper.setScalarModeToUsePointFieldData()
    dataArray = currentPolyData.getPointData().getArrayByName(arrayName)
  } else {
    mapper.setScalarModeToUseCellFieldData()
    dataArray = currentPolyData.getCellData().getArrayByName(arrayName)
  }
  if (!dataArray) {
    return
  }

  mapper.setColorByArrayName(arrayName)
  mapper.setScalarVisibility(true)

  const range = dataArray.getRange()
  const lut = vtkColorTransferFunction.newInstance()
  const preset = vtkColorMaps.getPresetByName(colorPreset.value)
  if (preset) {
    lut.applyColorMap(preset)
  }
  lut.setMappingRange(range[0], range[1])
  lut.updateRange()
  mapper.setLookupTable(lut)

  scalarBarActor = vtkScalarBarActor.newInstance()
  scalarBarActor.setScalarsToColors(lut)
  renderer.addActor(scalarBarActor)

  renderWindow.render()
}

function createReader(ext: string) {
  switch (ext) {
    case 'vtp':
      return vtkXMLPolyDataReader.newInstance()
    case 'stl':
      return vtkSTLReader.newInstance()
    case 'obj':
      return vtkOBJReader.newInstance()
    default:
      return null
  }
}

function parseData(reader: any, arrayBuffer: ArrayBuffer, ext: string) {
  if (ext === 'vtp' || ext === 'stl') {
    reader.parseAsArrayBuffer(arrayBuffer)
  } else if (ext === 'obj') {
    reader.parseAsText(new TextDecoder().decode(arrayBuffer))
  }
}

async function fetchDatasetArrayBuffer(datasetPath: string): Promise<ArrayBuffer | null> {
  const candidates = buildDatasetFileCandidates(datasetPath)
  let lastError: Error | null = null

  for (let i = 0; i < candidates.length; i += 1) {
    const resp = await fetch(candidates[i], { headers: authHeaders() })
    if (resp.status === 401) {
      await handleUnauthorized()
      return null
    }
    if (resp.status === 404 && i < candidates.length - 1) {
      lastError = new Error('下载失败: HTTP 404')
      continue
    }
    if (!resp.ok) {
      throw new Error(`下载失败: HTTP ${resp.status}`)
    }
    return await resp.arrayBuffer()
  }

  throw lastError || new Error('下载失败')
}

async function requestDatasetPreviewPath(datasetPath: string): Promise<string | null> {
  const resp = await fetch(buildDatasetPreviewUrl(datasetPath), { headers: authHeaders() })
  if (resp.status === 401) {
    await handleUnauthorized()
    return null
  }
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({}))
    throw new Error(err.detail || `预览转换失败: HTTP ${resp.status}`)
  }
  const payload = await resp.json()
  return normalizeViewerPath(payload.path || '')
}

async function loadDataset(datasetPath: string, sizeHuman: string) {
  const normalizedPath = normalizeViewerPath(datasetPath)
  const displayName = baseName(normalizedPath)
  activeDatasetPath.value = normalizedPath
  loadingModel.value = true
  loadingText.value = `正在下载 ${displayName}...`
  errorToast.value = ''

  try {
    let parseExt = (displayName.split('.').pop() || '').toLowerCase()
    let resolvedPath = normalizedPath
    if (parseExt === 'vtu') {
      loadingText.value = '正在转换 VTU 预览...'
      const converted = await requestDatasetPreviewPath(normalizedPath)
      if (!converted) {
        return
      }
      resolvedPath = converted
      parseExt = 'vtp'
    }

    const startTime = performance.now()
    const arrayBuffer = await fetchDatasetArrayBuffer(resolvedPath)
    if (arrayBuffer === null) {
      return
    }
    const downloadTime = ((performance.now() - startTime) / 1000).toFixed(2)

    loadingText.value = `解析 ${displayName}...`
    const reader = createReader(parseExt)
    if (!reader) {
      throw new Error(`不支持的格式: .${parseExt}`)
    }

    parseData(reader, arrayBuffer, parseExt)
    const output = reader.getOutputData(0)
    if (!output) {
      throw new Error('解析失败：无输出数据')
    }

    currentPolyData = output

    if (currentActor) {
      renderer.removeActor(currentActor)
      currentActor = null
    }
    if (scalarBarActor) {
      renderer.removeActor(scalarBarActor)
      scalarBarActor = null
    }

    const mapper = vtkMapper.newInstance()
    mapper.setInputData(output)

    currentActor = vtkActor.newInstance()
    currentActor.setMapper(mapper)
    renderer.addActor(currentActor)

    populateScalarFields(output)
    applyRepresentation()
    applyOpacity()
    renderer.resetCamera()
    renderWindow.render()

    modelMeta.value = {
      name: displayName,
      points: output.getNumberOfPoints ? output.getNumberOfPoints() : 0,
      cells: output.getNumberOfCells ? output.getNumberOfCells() : 0,
      downloadTime,
      sizeHuman: sizeHuman || '-',
    }
  } catch (error) {
    showError(error instanceof Error ? error.message : '加载数据集失败')
  } finally {
    loadingModel.value = false
  }
}

async function loadDatasetList(path: string) {
  const requestedPath = normalizeViewerPath(path)
  currentBrowsePath.value = requestedPath
  listLoading.value = true
  listStatusText.value = '加载中...'
  listError.value = ''

  try {
    const resp = await fetch(buildDatasetListUrl(requestedPath), { headers: authHeaders() })
    if (resp.status === 401) {
      await handleUnauthorized()
      return
    }
    if (!resp.ok) {
      throw new Error(`HTTP ${resp.status}`)
    }
    const payload = extractDatasetItems(await resp.json())
    currentBrowsePath.value = payload.path || requestedPath
    datasets.value = payload.items
    listLoading.value = false

    if (pendingOpenPath) {
      const targetPath = pendingOpenPath
      pendingOpenPath = ''
      await loadDataset(targetPath, '')
    }
  } catch (error) {
    listLoading.value = false
    listError.value = `加载失败: ${error instanceof Error ? error.message : '未知错误'}`
  }
}

onMounted(async () => {
  if (!localStorage.getItem(PORTAL_TOKEN_KEY)) {
    await handleUnauthorized()
    return
  }

  const rawQueryPath = typeof route.query.path === 'string' ? route.query.path : ''
  const initialPath = normalizeViewerPath(rawQueryPath)
  if (initialPath && initialPath.includes('.')) {
    pendingOpenPath = initialPath
    currentBrowsePath.value = parentPath(initialPath)
  } else {
    currentBrowsePath.value = initialPath
  }

  initVTK()
  applyAxes()
  await loadDatasetList(currentBrowsePath.value)
})

onBeforeUnmount(() => {
  window.removeEventListener('resize', onWindowResize)
  window.clearTimeout(errorTimer)
  if (fpsRafId) {
    window.cancelAnimationFrame(fpsRafId)
  }
  if (grw && typeof grw.delete === 'function') {
    grw.delete()
  }
  grw = null
  renderer = null
  renderWindow = null
})
</script>

<style scoped>
.viewer-layout {
  --bg-dark: #1a1a2e;
  --bg-panel: #16213e;
  --bg-card: #1e2a45;
  --border: #2a3a5c;
  --text: #e0e0e0;
  --text-muted: #8899aa;
  --accent: #4fc3f7;
  --accent-hover: #29b6f6;
  --danger: #ef5350;
  display: flex;
  height: 100vh;
  background: var(--bg-dark);
  color: var(--text);
}

.viewer-sidebar {
  width: 280px;
  min-width: 280px;
  background: var(--bg-panel);
  border-right: 1px solid var(--border);
  display: flex;
  flex-direction: column;
  overflow-y: auto;
}

.viewer-sidebar__header {
  padding: 1rem;
  border-bottom: 1px solid var(--border);
}

.viewer-sidebar__title {
  font-size: 1.1rem;
  font-weight: 600;
  color: var(--accent);
}

.viewer-sidebar__subtitle {
  font-size: 0.75rem;
  color: var(--text-muted);
  margin-top: 0.25rem;
}

.viewer-back-link {
  display: inline-flex;
  align-items: center;
  gap: 0.3rem;
  color: var(--text-muted);
  text-decoration: none;
  font-size: 0.8rem;
  margin-top: 0.5rem;
}

.viewer-back-link:hover {
  color: var(--accent);
}

.viewer-sidebar__section {
  padding: 0.75rem 1rem;
  border-bottom: 1px solid var(--border);
}

.viewer-sidebar__section-title {
  font-size: 0.8rem;
  font-weight: 600;
  color: var(--text-muted);
  text-transform: uppercase;
  letter-spacing: 0.5px;
  margin-bottom: 0.5rem;
}

.viewer-dataset-path {
  margin-bottom: 0.5rem;
  font-size: 0.75rem;
  color: var(--accent);
  word-break: break-all;
}

.viewer-muted {
  color: var(--text-muted);
  font-size: 0.85rem;
}

.viewer-dataset-list {
  list-style: none;
  margin: 0;
  padding: 0;
  max-height: 300px;
  overflow-y: auto;
}

.viewer-dataset-item {
  padding: 0.5rem 0.75rem;
  border-radius: 6px;
  cursor: pointer;
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 0.85rem;
}

.viewer-dataset-item:hover {
  background: var(--bg-card);
}

.viewer-dataset-item--active {
  background: var(--bg-card);
  border: 1px solid var(--accent);
}

.viewer-dataset-item__name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  flex: 1;
}

.viewer-dataset-item__name--dir {
  color: var(--accent);
  font-weight: 600;
}

.viewer-dataset-item__size {
  color: var(--text-muted);
  font-size: 0.75rem;
  margin-left: 0.5rem;
  flex-shrink: 0;
}

.viewer-dataset-empty {
  color: var(--text-muted);
  font-size: 0.85rem;
  padding: 0.5rem 0;
  text-align: center;
}

.viewer-dataset-empty span {
  font-size: 0.75rem;
}

.viewer-control-group {
  margin-bottom: 0.75rem;
}

.viewer-control-group label {
  display: block;
  font-size: 0.8rem;
  color: var(--text-muted);
  margin-bottom: 0.25rem;
}

.viewer-control-group select,
.viewer-control-group input {
  width: 100%;
  padding: 0.4rem 0.6rem;
  background: var(--bg-card);
  border: 1px solid var(--border);
  border-radius: 4px;
  color: var(--text);
  font-size: 0.85rem;
}

.viewer-checkbox-row {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  font-size: 0.85rem;
  cursor: pointer;
}

.viewer-btn {
  display: block;
  width: 100%;
  padding: 0.45rem 0.8rem;
  border: none;
  border-radius: 4px;
  background: var(--accent);
  color: #000;
  font-size: 0.85rem;
  font-weight: 600;
  cursor: pointer;
}

.viewer-btn:hover {
  background: var(--accent-hover);
}

.viewer-model-info {
  font-size: 0.8rem;
  color: var(--text-muted);
  line-height: 1.5;
}

.viewer-render-area {
  flex: 1;
  position: relative;
  overflow: hidden;
  background: #0d1117;
}

.viewer-overlay {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-direction: column;
  gap: 1rem;
  background: rgba(13, 17, 23, 0.85);
  z-index: 10;
}

.viewer-spinner {
  width: 48px;
  height: 48px;
  border: 4px solid var(--border);
  border-top-color: var(--accent);
  border-radius: 50%;
  animation: viewer-spin 0.8s linear infinite;
}

@keyframes viewer-spin {
  to {
    transform: rotate(360deg);
  }
}

.viewer-overlay__text {
  font-size: 1rem;
  color: var(--text-muted);
}

.viewer-welcome {
  text-align: center;
  color: var(--text-muted);
}

.viewer-welcome__title {
  font-size: 1.2rem;
  color: var(--text);
  margin-bottom: 0.25rem;
}

.viewer-welcome__desc {
  font-size: 0.9rem;
}

.viewer-status-bar {
  position: absolute;
  bottom: 0;
  right: 0;
  background: rgba(22, 33, 62, 0.9);
  border-top: 1px solid var(--border);
  border-left: 1px solid var(--border);
  border-radius: 8px 0 0 0;
  padding: 0.4rem 0.8rem;
  display: flex;
  gap: 1rem;
  font-size: 0.75rem;
  color: var(--text-muted);
  z-index: 5;
}

.viewer-status-bar__value {
  color: var(--accent);
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}

.viewer-error-toast {
  position: absolute;
  top: 1rem;
  left: 50%;
  transform: translateX(-50%);
  background: var(--danger);
  color: #fff;
  padding: 0.5rem 1.2rem;
  border-radius: 6px;
  font-size: 0.85rem;
  z-index: 20;
}
</style>
