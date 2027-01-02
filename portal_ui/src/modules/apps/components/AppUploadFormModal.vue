<template>
  <UiDialog
    :open="open"
    :title="dialogTitle"
    subtitle="无需手写 manifest.json；上传安装包后平台会自动识别入口文件并生成底层运行描述。"
    size="lg"
    test-id="app-upload-form-modal"
    @close="emit('close')"
  >
    <form class="upload-form" @submit.prevent="submitForm">
      <div v-if="errorMessage" class="upload-form__alert upload-form__alert--error" role="alert" data-testid="upload-form-error">
        {{ errorMessage }}
      </div>

      <fieldset class="form-section">
        <legend>基础信息</legend>
        <div class="form-grid">
          <label class="field">
            <span>App 名称 *</span>
            <input
              v-model.trim="form.name"
              type="text"
              required
              minlength="2"
              maxlength="64"
              placeholder="例如：板坯冷却温度计算器"
              data-testid="upload-name-input"
              @blur="handleNameBlur"
            >
            <small v-if="duplicateWarning" class="field__warn" data-testid="upload-dup-warning">{{ duplicateWarning }}</small>
          </label>

          <label class="field">
            <span>版本号（语义化）*</span>
            <input
              v-model.trim="form.version"
              type="text"
              required
              placeholder="1.0.0"
              data-testid="upload-version-input"
            >
          </label>
        </div>

        <div class="form-grid form-grid--meta">
          <label class="field">
            <span>运行形态 *</span>
            <select v-model="form.runtime_kind" data-testid="upload-runtime-select">
              <option v-for="opt in runtimeOptions" :key="opt.value" :value="opt.value">
                {{ opt.label }}
              </option>
            </select>
          </label>

          <label class="field">
            <span>可见范围</span>
            <select v-model="form.visibility" data-testid="upload-visibility-select">
              <option value="public">全平台公开</option>
              <option value="department">本部门共享</option>
              <option value="private">仅自己私用</option>
            </select>
          </label>

          <label class="field">
            <span>内置图标</span>
            <select v-model="form.icon">
              <option value="desktop">通用仿真</option>
              <option value="calculate">计算公式</option>
              <option value="layers">网格与多物理场</option>
              <option value="globe">Web 应用</option>
              <option value="terminal">命令行求解器</option>
            </select>
          </label>
        </div>

        <label class="field">
          <span>一句话简介 *</span>
          <input
            v-model.trim="form.summary"
            type="text"
            required
            maxlength="200"
            placeholder="说明输入、计算功能与典型用途"
            data-testid="upload-summary-input"
          >
        </label>
      </fieldset>

      <fieldset class="form-section">
        <legend>运行参数与上传包（自动探测入口）</legend>

        <template v-if="needsPackageUpload">
          <div class="upload-box">
            <label class="upload-box__picker">
              <span>{{ uploadHint }}</span>
              <input
                type="file"
                :accept="acceptedExtensions"
                data-testid="upload-file-input"
                @change="handleFileChange"
              >
            </label>
            <div v-if="uploading" class="upload-progress" data-testid="upload-progress-box">
              <div class="upload-progress__head">
                <span class="upload-progress__text">{{ uploadStatusText }}</span>
                <button
                  type="button"
                  class="upload-progress__cancel"
                  data-testid="upload-cancel-btn"
                  @click="cancelUpload"
                >
                  取消上传
                </button>
              </div>
              <div class="upload-progress__bar" role="progressbar" :aria-valuenow="uploadProgress.percent" aria-valuemin="0" aria-valuemax="100">
                <div class="upload-progress__fill" :style="{ width: `${uploadProgress.percent}%` }" />
              </div>
            </div>
            <p v-else-if="inspectResult" class="upload-box__meta upload-box__meta--ok" data-testid="upload-inspect-summary">
              已校验：{{ inspectResult.original_filename }} · {{ formatBytes(inspectResult.size_bytes) }} · SHA-256 {{ inspectResult.sha256.slice(0, 12) }}...
              <template v-if="inspectResult.binary_info?.arch"> · {{ inspectResult.binary_info.arch }}</template>
              <template v-if="uploadInstantHit"> · 已秒传复用暂存包</template>
            </p>
            <p
              v-if="inspectResult?.sdk_detection && props.category !== 'compute_tool'"
              class="upload-box__meta"
              :class="{ 'upload-box__meta--sdk': inspectResult.sdk_detection.detected }"
              data-testid="upload-sdk-detection-note"
            >
              {{ inspectResult.sdk_detection.note }}
            </p>
          </div>

          <label class="field">
            <span>入口文件（自动探测下拉选择）*</span>
            <input
              v-if="entryOptionItems.length > 6"
              v-model.trim="entryFilter"
              type="search"
              placeholder="输入关键字快速筛选入口 HTML（支持按中文标题或路径过滤）..."
              data-testid="upload-entry-filter"
            >
            <select
              v-if="entryOptionItems.length > 0"
              v-model="form.entry_file"
              data-testid="upload-entry-select"
            >
              <option v-for="opt in filteredEntryOptionItems" :key="opt.value" :value="opt.value">
                {{ opt.label }}
              </option>
            </select>
            <input
              v-else
              v-model.trim="form.entry_file"
              type="text"
              :placeholder="defaultEntryPlaceholder"
              data-testid="upload-entry-input"
            >
            <small v-if="entryCandidates.length > 1" class="field__hint" data-testid="upload-multi-entry-hint">
              已识别 {{ entryCandidates.length }} 个入口文件<template v-if="inspectResult?.supports_auto_hub">（其中 {{ inspectResult.real_html_count }} 个有效工具，默认推荐自动生成聚合导航页，也可手动单选指定 HTML）</template><template v-else>，请手动下拉选择本次发布的主入口</template>。
            </small>
          </label>
        </template>

        <template v-if="form.runtime_kind === 'static_h5'">
          <label class="field">
            <span>打开方式</span>
            <select v-model="openMode">
              <option value="embedded">门户跨源沙箱内嵌打开</option>
              <option value="new_tab">独立新标签页全屏打开</option>
            </select>
          </label>
        </template>

        <template v-if="form.runtime_kind === 'external_web'">
          <div class="form-grid">
            <label class="field">
              <span>第三方系统入口 URL *</span>
              <input
                v-model.trim="form.entry_url"
                type="url"
                required
                placeholder="https://sim.example.internal/app"
                data-testid="upload-entry-url-input"
              >
            </label>
            <label class="field">
              <span>打开方式</span>
              <select v-model="openMode">
                <option value="new_tab">新标签页跳转</option>
                <option value="embedded">门户工作区内嵌 iframe</option>
              </select>
            </label>
          </div>
          <div v-if="props.category !== 'compute_tool' && form.sdk_mode === 'enabled'" class="form-grid">
            <label class="field">
              <span>L2 任务对接方向</span>
              <select v-model="callbackMode">
                <option value="push_sdk">第三方主动回调 /api/app-sdk/v1</option>
                <option value="webhook">门户按 Webhook 主动调度</option>
              </select>
            </label>
            <label v-if="callbackMode === 'webhook'" class="field">
              <span>取消任务 Webhook URL</span>
              <input v-model.trim="cancelWebhookUrl" type="url" placeholder="https://sim.example.internal/api/cancel">
            </label>
          </div>
        </template>

        <template v-if="form.runtime_kind === 'win_exe'">
          <div class="form-grid">
            <label class="field">
              <span>安全启动参数（选填，支持 {workspace_dir} / {output_dir}）</span>
              <input v-model.trim="safeArgsTemplate" type="text" placeholder="--work {workspace_dir}">
            </label>
            <label class="field">
              <span>单机最大并发数</span>
              <input v-model.number="maxConcurrent" type="number" min="1" max="64">
            </label>
          </div>
          <label v-if="effectiveSdkEnabled" class="field">
            <span>L2 通信模式</span>
            <select v-model="sidecarMode">
              <option value="output_dir_auto">零代码：环境变量 + 输出目录自动归档</option>
              <option value="local_http_sdk">本地 HTTP SDK 主动上报进度与日志</option>
            </select>
          </label>
        </template>

        <template v-if="form.runtime_kind === 'linux_bin'">
          <div class="form-grid">
            <label class="field">
              <span>界面运行模式</span>
              <select v-model="linuxUiMode">
                <option value="gui_vnc">图形界面（Web VNC）</option>
                <option value="tui_ssh">交互终端（Web SSH）</option>
                <option value="headless_batch">无界面命令行批处理</option>
              </select>
            </label>
            <label class="field">
              <span>CPU 核心 / 内存 (MB)</span>
              <div class="inline-pair">
                <input v-model.number="linuxCpuCores" type="number" min="1" max="8">
                <input v-model.number="linuxMemoryMb" type="number" min="512" max="16384" step="512">
              </div>
            </label>
          </div>
        </template>

        <template v-if="form.runtime_kind === 'remote_instance'">
          <div class="form-grid">
            <label class="field">
              <span>目标主机地址 *</span>
              <input v-model.trim="remoteHostname" type="text" required placeholder="10.0.9.50">
            </label>
            <label class="field">
              <span>协议 / 端口</span>
              <div class="inline-pair">
                <select v-model="remoteProtocol">
                  <option value="rdp">RDP</option>
                  <option value="vnc">VNC</option>
                  <option value="ssh">SSH</option>
                </select>
                <input v-model.number="remotePort" type="number" min="1" max="65535">
              </div>
            </label>
          </div>
        </template>

        <label class="field">
          <span>使用说明（选填 Markdown）</span>
          <textarea v-model="form.manual_md" rows="3" placeholder="填写输入数据格式、参数说明与结果解释..." />
        </label>
      </fieldset>

      <details
        v-if="props.category !== 'compute_tool'"
        class="advanced-sdk"
        :open="advancedSdkOpen"
        data-testid="upload-advanced-sdk"
        @toggle="advancedSdkOpen = ($event.target as HTMLDetailsElement).open"
      >
        <summary>高级集成（SDK 任务管控，可选，默认自动识别）</summary>
        <div class="advanced-sdk__body">
          <label class="field">
            <span>SDK 接入策略</span>
            <select v-model="form.sdk_mode" data-testid="upload-sdk-mode-select">
              <option value="auto">自动识别（推荐，未检测到平台 SDK 时按 L1 轻量打开）</option>
              <option value="disabled">强制纯 L1 打开（不预建任务、不挂内网、不签发凭证）</option>
              <option value="enabled">手动启用 L2 SDK 接入（适用于加壳单文件或第三方回调）</option>
            </select>
          </label>
          <p class="field__hint">
            未接入 SDK 的应用无需选择此项；第三方独立 Web 应用如需后端换票，上架前也可在「我的应用」点击「SDK 凭证」按需签发。
          </p>
        </div>
      </details>
    </form>

    <template #footer>
      <button type="button" class="ui-btn" @click="emit('close')">取消</button>
      <button
        type="button"
        class="ui-btn"
        :disabled="submitting || uploading"
        data-testid="upload-save-draft"
        @click="save(false)"
      >
        保存草稿
      </button>
      <button
        type="button"
        class="ui-btn ui-btn--primary"
        :disabled="submitting || uploading"
        data-testid="upload-submit-review"
        @click="save(true)"
      >
        {{ submitting ? '提交中...' : '保存并提交审核' }}
      </button>
    </template>
  </UiDialog>
</template>

<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'

import UiDialog from '@/components/ui/UiDialog.vue'
import {
  checkDuplicateAppName,
  createUserAppDraft,
  precheckPackageFileLocally,
  submitUserAppReview,
  uploadAndInspectPackage,
  type UploadProgressState,
} from '@/modules/apps/services/api/userApps'
import type {
  AppVisibility,
  BusinessCategory,
  RuntimeKind,
  SdkMode,
  UploadInspectResult,
} from '@/modules/apps/types'

const props = defineProps<{
  open: boolean
  category: BusinessCategory
}>()

const emit = defineEmits<{
  close: []
  saved: [payload: { autoPublished?: boolean }]
}>()

const categoryLabels: Record<BusinessCategory, string> = {
  simulation_resource: '仿真资源',
  simulation_app: '仿真 App',
  compute_tool: '仿真计算工具',
}

const runtimeCatalog: Record<BusinessCategory, Array<{ value: RuntimeKind; label: string }>> = {
  simulation_resource: [
    { value: 'remote_instance', label: '远程节点软件实例（RDP / VNC / SSH）' },
    { value: 'external_web', label: '大型独立 B/S 仿真集群' },
  ],
  simulation_app: [
    { value: 'static_h5', label: '纯前端静态包（H5 + JS + CSS .zip）' },
    { value: 'external_web', label: '第三方独立 B/S Web 系统' },
    { value: 'win_exe', label: 'Windows 可执行程序（.exe / .zip 便携包）' },
    { value: 'linux_bin', label: 'Linux 可执行程序（AppImage / .tar.gz / ELF）' },
  ],
  compute_tool: [
    { value: 'static_h5', label: '纯前端静态包（H5 + JS + CSS .zip）' },
    { value: 'external_web', label: '第三方独立 B/S Web 工具' },
    { value: 'win_exe', label: 'Windows 可执行程序（.exe / .zip 便携包）' },
    { value: 'linux_bin', label: 'Linux 可执行程序（AppImage / .tar.gz / ELF）' },
  ],
}

const dialogTitle = computed(() => `上传 / 申报：${categoryLabels[props.category]}`)
const runtimeOptions = computed(() => runtimeCatalog[props.category])

const form = reactive({
  name: '',
  app_code: '',
  version: '1.0.0',
  runtime_kind: 'static_h5' as RuntimeKind,
  sdk_mode: 'auto' as SdkMode,
  visibility: 'public' as AppVisibility,
  icon: 'desktop',
  summary: '',
  manual_md: '',
  entry_file: 'index.html',
  entry_url: '',
})

const advancedSdkOpen = ref(false)
const effectiveSdkEnabled = computed(() => {
  if (props.category === 'compute_tool') return false
  if (form.sdk_mode === 'disabled') return false
  if (form.sdk_mode === 'enabled') return true
  return Boolean(inspectResult.value?.sdk_detection?.detected)
})

const openMode = ref<'embedded' | 'new_tab'>('embedded')
const callbackMode = ref<'push_sdk' | 'webhook'>('push_sdk')
const cancelWebhookUrl = ref('')
const safeArgsTemplate = ref('')
const maxConcurrent = ref(1)
const sidecarMode = ref<'output_dir_auto' | 'local_http_sdk'>('output_dir_auto')
const linuxUiMode = ref<'gui_vnc' | 'tui_ssh' | 'headless_batch'>('gui_vnc')
const linuxCpuCores = ref(2)
const linuxMemoryMb = ref(2048)
const remoteHostname = ref('')
const remoteProtocol = ref<'rdp' | 'vnc' | 'ssh'>('rdp')
const remotePort = ref(3389)

const uploading = ref(false)
const submitting = ref(false)
const errorMessage = ref('')
const duplicateWarning = ref('')
const inspectResult = ref<UploadInspectResult | null>(null)
const entryFilter = ref('')
const uploadInstantHit = ref(false)
const uploadingFileName = ref('')
const uploadProgress = reactive<UploadProgressState>({
  phase: 'uploading',
  loaded: 0,
  total: 0,
  percent: 0,
  speedBytesPerSec: 0,
  etaSeconds: null,
  resumed: false,
})
let uploadAbortController: AbortController | null = null

function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return '0 B'
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

const uploadStatusText = computed(() => {
  if (uploadProgress.phase === 'inspecting') {
    return `上传完成（${formatBytes(uploadProgress.total)}），正在服务端校验文件头、计算 SHA-256 并探测入口...`
  }
  const speedText =
    uploadProgress.speedBytesPerSec > 0
      ? ` · ${(uploadProgress.speedBytesPerSec / (1024 * 1024)).toFixed(2)} MB/s`
      : ''
  const etaText =
    uploadProgress.etaSeconds !== null && uploadProgress.etaSeconds > 0
      ? ` · 剩余约 ${uploadProgress.etaSeconds}s`
      : ''
  const resumeTag = uploadProgress.resumed ? '（断点续传）' : ''
  return `正在上传 ${uploadingFileName.value}${resumeTag}：${uploadProgress.percent}%（${formatBytes(uploadProgress.loaded)} / ${formatBytes(uploadProgress.total)}）${speedText}${etaText}`
})

function cancelUpload() {
  if (uploadAbortController) {
    uploadAbortController.abort()
    uploadAbortController = null
  }
}

const needsPackageUpload = computed(() =>
  ['static_h5', 'win_exe', 'linux_bin'].includes(form.runtime_kind),
)

const acceptedExtensions = computed(() => {
  if (form.runtime_kind === 'static_h5') return '.zip'
  if (form.runtime_kind === 'win_exe') return '.exe,.zip'
  if (form.runtime_kind === 'linux_bin') return '.AppImage,.tar.gz,.tgz,.bin,.elf'
  return ''
})

const uploadHint = computed(() => {
  if (form.runtime_kind === 'static_h5') return '选择 .zip 静态包（平台自动扫描所有 .html 入口）'
  if (form.runtime_kind === 'win_exe') return '选择单文件 .exe 或便携目录 .zip 包'
  return '选择 .AppImage、.tar.gz 自包含包或静态 ELF 64-bit 文件'
})

const defaultEntryPlaceholder = computed(() => {
  if (form.runtime_kind === 'static_h5') return 'index.html'
  if (form.runtime_kind === 'win_exe') return 'app.exe'
  return 'bin/solver'
})

const entryCandidates = computed(() => {
  if (!inspectResult.value) return []
  if (form.runtime_kind === 'static_h5') return inspectResult.value.html_candidates
  if (form.runtime_kind === 'win_exe') return inspectResult.value.exe_candidates
  return inspectResult.value.exec_candidates
})

const entryOptionItems = computed(() => {
  if (!inspectResult.value) return [] as Array<{ value: string; label: string }>
  if (form.runtime_kind === 'static_h5') {
    const items: Array<{ value: string; label: string }> = []
    if (inspectResult.value.supports_auto_hub) {
      const count = inspectResult.value.real_html_count || inspectResult.value.html_candidates.length
      items.push({
        value: '__auto_hub__',
        label: `【推荐】自动生成多工具聚合导航页（聚合全部 ${count} 个工具）`,
      })
    }
    const rich = inspectResult.value.html_entries
    if (rich && rich.length > 0) {
      for (const entry of rich) {
        const prefix = entry.is_utility ? '[辅助/旧版] ' : ''
        const title = entry.title ? `${entry.title} — ` : ''
        items.push({ value: entry.path, label: `${prefix}${title}${entry.path}` })
      }
      return items
    }
    for (const cand of inspectResult.value.html_candidates) {
      items.push({ value: cand, label: cand })
    }
    return items
  }
  return entryCandidates.value.map((cand) => ({ value: cand, label: cand }))
})

const filteredEntryOptionItems = computed(() => {
  const q = entryFilter.value.trim().toLowerCase()
  if (!q) return entryOptionItems.value
  const matched = entryOptionItems.value.filter(
    (item) => item.value === '__auto_hub__' || item.label.toLowerCase().includes(q) || item.value.toLowerCase().includes(q),
  )
  return matched.length > 0 ? matched : entryOptionItems.value
})

watch(
  () => [props.open, props.category] as const,
  ([isOpen, cat]) => {
    if (!isOpen) {
      cancelUpload()
      return
    }
    errorMessage.value = ''
    duplicateWarning.value = ''
    inspectResult.value = null
    uploadInstantHit.value = false
    entryFilter.value = ''
    form.runtime_kind = runtimeCatalog[cat][0].value
    form.sdk_mode = cat === 'compute_tool' ? 'disabled' : 'auto'
    advancedSdkOpen.value = false
    form.entry_file = form.runtime_kind === 'static_h5' ? 'index.html' : ''
    form.entry_url = ''
  },
)

watch(
  () => form.runtime_kind,
  () => {
    cancelUpload()
    inspectResult.value = null
    uploadInstantHit.value = false
    if (form.runtime_kind === 'static_h5') {
      form.entry_file = 'index.html'
      openMode.value = 'embedded'
    } else if (form.runtime_kind === 'external_web') {
      openMode.value = 'new_tab'
    } else {
      form.entry_file = ''
    }
  },
)

async function handleNameBlur() {
  if (form.name.trim().length < 2) {
    duplicateWarning.value = ''
    return
  }
  try {
    const res = await checkDuplicateAppName(form.name.trim(), props.category)
    duplicateWarning.value = res.data.duplicate
      ? `检测到同名应用「${res.data.existing_name}」，若后台启用防重开关将被拦截`
      : ''
  } catch {
    duplicateWarning.value = ''
  }
}

async function handleFileChange(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return

  errorMessage.value = ''
  uploadInstantHit.value = false
  const localErr = await precheckPackageFileLocally(form.runtime_kind, file)
  if (localErr) {
    inspectResult.value = null
    errorMessage.value = localErr
    input.value = ''
    return
  }

  cancelUpload()
  uploadAbortController = new AbortController()
  uploadingFileName.value = file.name
  uploadProgress.phase = 'uploading'
  uploadProgress.loaded = 0
  uploadProgress.total = file.size
  uploadProgress.percent = 0
  uploadProgress.speedBytesPerSec = 0
  uploadProgress.etaSeconds = null
  uploadProgress.resumed = false
  uploading.value = true

  try {
    const res = await uploadAndInspectPackage(form.runtime_kind, file, {
      signal: uploadAbortController.signal,
      onProgress: (state) => {
        uploadProgress.phase = state.phase
        uploadProgress.loaded = state.loaded
        uploadProgress.total = state.total
        uploadProgress.percent = state.percent
        uploadProgress.speedBytesPerSec = state.speedBytesPerSec
        uploadProgress.etaSeconds = state.etaSeconds
        uploadProgress.resumed = state.resumed
      },
    })
    inspectResult.value = res.data
    uploadInstantHit.value = Boolean(res.data.instant_hit)
    if (res.data.suggested_entry) {
      form.entry_file = res.data.suggested_entry
    }
    if (props.category !== 'compute_tool' && res.data.sdk_detection?.detected) {
      advancedSdkOpen.value = true
    }
  } catch (error) {
    inspectResult.value = null
    const errObj = error as { name?: string; code?: string }
    if (errObj?.name === 'AbortError' || errObj?.name === 'CanceledError' || errObj?.code === 'ERR_CANCELED') {
      errorMessage.value = '已取消上传'
    } else {
      errorMessage.value = extractError(error, '上传探包失败')
    }
  } finally {
    uploading.value = false
    uploadAbortController = null
    input.value = ''
  }
}

function buildFormConfig(): Record<string, unknown> {
  if (form.runtime_kind === 'static_h5') {
    return {
      open_mode: openMode.value,
      sdk_permissions: effectiveSdkEnabled.value ? ['workspace_read', 'workspace_write', 'task_lifecycle'] : [],
    }
  }
  if (form.runtime_kind === 'external_web') {
    return {
      open_mode: openMode.value,
      callback_mode: callbackMode.value,
      cancel_webhook_url: callbackMode.value === 'webhook' ? cancelWebhookUrl.value : '',
    }
  }
  if (form.runtime_kind === 'win_exe') {
    return {
      safe_args_template: safeArgsTemplate.value,
      max_concurrent: maxConcurrent.value,
      sidecar_mode: sidecarMode.value,
    }
  }
  if (form.runtime_kind === 'linux_bin') {
    return {
      ui_mode: linuxUiMode.value,
      cpu_cores: linuxCpuCores.value,
      memory_mb: linuxMemoryMb.value,
    }
  }
  return {
    hostname: remoteHostname.value,
    protocol: remoteProtocol.value,
    port: remotePort.value,
  }
}

function extractError(error: unknown, fallback: string) {
  if (error && typeof error === 'object' && 'response' in error) {
    const resp = (error as {
      response?: {
        data?: {
          detail?: { message?: string } | Array<{ msg?: string; loc?: Array<string | number> }> | string
        }
      }
    }).response
    const detail = resp?.data?.detail
    if (typeof detail === 'string') return detail
    if (Array.isArray(detail)) {
      if (detail.length > 0) {
        return detail
          .map((item) => {
            const field = Array.isArray(item.loc) ? item.loc.filter((part) => part !== 'body').join('.') : ''
            return field ? `${field}: ${item.msg || '参数无效'}` : (item.msg || '参数无效')
          })
          .join('；')
      }
      return fallback
    }
    if (detail && typeof detail === 'object' && detail.message) return detail.message
  }
  return error instanceof Error ? error.message : fallback
}

async function save(submitImmediately: boolean) {
  errorMessage.value = ''
  submitting.value = true
  try {
    const resolvedSdkMode: SdkMode = props.category === 'compute_tool' ? 'disabled' : form.sdk_mode
    const createRes = await createUserAppDraft({
      business_category: props.category,
      runtime_kind: form.runtime_kind,
      sdk_mode: resolvedSdkMode,
      integration_tier: resolvedSdkMode === 'enabled' ? 'tier2_sdk' : 'tier1_launch',
      name: form.name,
      app_code: form.app_code,
      version: form.version,
      visibility: form.visibility,
      icon: form.icon,
      summary: form.summary,
      manual_md: form.manual_md,
      entry_file: form.entry_file,
      entry_url: form.entry_url,
      staged_upload_token: inspectResult.value?.staged_upload_token || null,
      form_config: buildFormConfig(),
    })
    let autoPublished = false
    if (submitImmediately) {
      const submitRes = await submitUserAppReview(createRes.data.app.id)
      autoPublished = Boolean(submitRes.data.auto_published)
    }
    emit('saved', { autoPublished })
    emit('close')
  } catch (error) {
    errorMessage.value = extractError(error, '保存应用失败')
  } finally {
    submitting.value = false
  }
}

function submitForm() {
  void save(true)
}
</script>

<style scoped>
.upload-form {
  display: grid;
  gap: 16px;
}

.upload-form__alert {
  padding: 10px 12px;
  border-radius: var(--portal-radius-sm);
  font-size: 13px;
}

.upload-form__alert--error {
  border: 1px solid var(--portal-danger-border);
  background: var(--portal-danger-surface);
  color: var(--portal-danger);
}

.form-section {
  display: grid;
  gap: 12px;
  margin: 0;
  padding: 14px;
  border: 1px solid var(--portal-border);
  border-radius: var(--portal-radius-md);
  background: var(--portal-surface-subtle);
}

.form-section legend {
  padding: 0 6px;
  font-size: 13px;
  font-weight: 700;
  color: var(--portal-ink);
}

.form-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.form-grid--meta {
  grid-template-columns: 1.6fr 1fr 1fr;
}

@media (max-width: 720px) {
  .form-grid,
  .form-grid--meta {
    grid-template-columns: 1fr;
  }
}

.field {
  display: grid;
  gap: 5px;
  font-size: 12.5px;
  color: var(--portal-body);
}

.field input,
.field select,
.field textarea {
  padding: 8px 10px;
  border: 1px solid var(--portal-border-strong);
  border-radius: var(--portal-radius-sm);
  background: var(--portal-surface);
  color: var(--portal-ink);
  font: inherit;
}

.field__warn {
  color: var(--portal-warning);
  font-size: 11.5px;
}

.field__hint {
  color: var(--portal-muted);
  font-size: 11.5px;
}

.inline-pair {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
}

.upload-box {
  display: grid;
  gap: 6px;
  padding: 12px;
  border: 1px dashed var(--portal-primary-border);
  border-radius: var(--portal-radius-sm);
  background: var(--portal-surface);
}

.upload-box__picker {
  display: grid;
  gap: 6px;
  font-size: 12.5px;
  font-weight: 600;
  color: var(--portal-ink);
}

.upload-box__meta {
  margin: 0;
  font-size: 12px;
  color: var(--portal-muted);
}

.upload-box__meta--ok {
  color: var(--portal-success);
}

.upload-box__meta--sdk {
  color: var(--portal-primary);
  font-weight: 600;
}

.advanced-sdk {
  border: 1px solid var(--portal-border);
  border-radius: var(--portal-radius-md);
  background: var(--portal-surface-subtle);
  padding: 10px 14px;
}

.advanced-sdk summary {
  cursor: pointer;
  font-size: 13px;
  font-weight: 600;
  color: var(--portal-body);
}

.advanced-sdk__body {
  display: grid;
  gap: 8px;
  margin-top: 10px;
}

.upload-progress {
  display: grid;
  gap: 6px;
}

.upload-progress__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.upload-progress__text {
  font-size: 12px;
  color: var(--portal-ink);
  font-variant-numeric: tabular-nums;
}

.upload-progress__cancel {
  padding: 2px 8px;
  border: 1px solid var(--portal-border-strong);
  border-radius: var(--portal-radius-sm);
  background: transparent;
  color: var(--portal-danger);
  font-size: 11.5px;
  cursor: pointer;
}

.upload-progress__bar {
  height: 8px;
  border-radius: 999px;
  background: var(--portal-border);
  overflow: hidden;
}

.upload-progress__fill {
  height: 100%;
  background: var(--portal-primary);
  transition: width 160ms linear;
}
</style>
