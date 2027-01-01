import { readonly, ref } from 'vue'

export const ONBOARDING_STORAGE_KEY = 'nercar_portal_onboarding_v1_seen'
export const REMOTE_USER_SPACE_DISPLAY = 'Workspace 上的 UserSpace'
export const REMOTE_USER_SPACE_UNC = '\\\\tsclient\\UserSpace'

export type OnboardingStepKey = 'upload' | 'launch' | 'find-drive' | 'exit'

export interface OnboardingTip {
  icon: 'folder' | 'upload' | 'shield' | 'layers' | 'maximize' | 'spark' | 'drive' | 'warning' | 'copy' | 'power' | 'clock' | 'tab'
  title: string
  description: string
  tone?: 'primary' | 'success' | 'warning' | 'neutral'
}

export interface OnboardingStep {
  key: OnboardingStepKey
  badge: string
  shortLabel: string
  title: string
  lead: string
  tips: OnboardingTip[]
  ctaLabel?: string
  ctaRoute?: string
  note?: string
}

export interface SoftwareLaunchHint {
  appName: string
  dialogKind: 'fluent_custom' | 'freecad_qt' | 'win32_native'
  headline: string
  detail: string
}

export const ONBOARDING_STEPS: readonly OnboardingStep[] = [
  {
    key: 'upload',
    badge: '步骤 01 / 04',
    shortLabel: '上传模型',
    title: '先把模型上传到「用户空间」',
    lead: '启动远程软件前，将 CAD / CAE 模型放入个人目录，计算结束后回到此处下载或直接 3D 在线查看结果。',
    tips: [
      {
        icon: 'upload',
        title: '支持常见工程文件与拖拽断点续传',
        description: '可直接拖放上传 .stp、.dwg、.FCStd、.cas/.dat、.vtu/.vtp 等文件，大文件支持分片续传。',
        tone: 'primary',
      },
      {
        icon: 'folder',
        title: '建议按目录规范归档',
        description: '推荐建立 Input、Cases、Output 子目录，便于在远程软件内快速区分输入模型与求解输出。',
        tone: 'neutral',
      },
      {
        icon: 'shield',
        title: '会话级网络盘自动映射',
        description: '启动任意软件时会自动挂载你的个人目录，无需手工配置服务器地址或凭据。',
        tone: 'success',
      },
    ],
    ctaLabel: '前往用户空间',
    ctaRoute: '/my/workspace',
  },
  {
    key: 'launch',
    badge: '步骤 02 / 04',
    shortLabel: '启动软件',
    title: '在仿真工作台一键启动，多应用并行不串台',
    lead: '在「仿真工作台」点击软件卡片即可在新标签页打开独立 RemoteApp 窗口，支持同时运行多款软件。',
    tips: [
      {
        icon: 'layers',
        title: '多软件独立标签并行',
        description: 'AutoCAD、Fluent、FreeCAD 等可同时打开，同账号会话令牌自动复用，互不踢下线。',
        tone: 'primary',
      },
      {
        icon: 'maximize',
        title: '长时挂机仿真保护',
        description: '非排队独立软件默认不因无键鼠操作回收，后台 Web Worker 持续保活，适合过夜连续求解。',
        tone: 'success',
      },
      {
        icon: 'spark',
        title: '剪贴板直接 Ctrl+V 与本地工作目录',
        description: '支持直接 Ctrl+V 粘贴文本；Fluent 等 CAE 软件默认本地启动目录，避免 UNC 报错弹窗。',
        tone: 'neutral',
      },
    ],
    ctaLabel: '前往仿真工作台',
    ctaRoute: '/compute',
  },
  {
    key: 'find-drive',
    badge: '步骤 03 / 04',
    shortLabel: '定位共享盘',
    title: '在软件内打开「Workspace 上的 UserSpace」或 U: 盘',
    lead: '不同仿真软件的文件选择器略有差异：原生窗口走「此电脑」，Fluent / FreeCAD 等可直接选 U: 盘。',
    tips: [
      {
        icon: 'drive',
        title: '原生对话框 vs 自绘对话框路径',
        description: '原生对话框：此电脑 → 重定向的驱动程序和文件夹 → Workspace 上的 UserSpace；Fluent / FreeCAD 等请直接选 U: 盘，或在地址栏粘贴 \\\\tsclient\\UserSpace 回车。',
        tone: 'primary',
      },
      {
        icon: 'warning',
        title: '计算成果务必保存到 UserSpace / U:',
        description: '远端本地 C: / D: 盘属于临时运行环境，不会同步回门户，请把最终结果写入 UserSpace。',
        tone: 'warning',
      },
      {
        icon: 'copy',
        title: '纯 ASCII 共享名保障 CAE 兼容性',
        description: '协议层统一使用 Workspace / UserSpace，可避免部分 ANSI/CAE 求解器因中文路径异常退出。',
        tone: 'neutral',
      },
    ],
    note: '提示：如需在软件地址栏直接跳转，可一键复制下方 UNC 路径后粘贴回车。',
  },
  {
    key: 'exit',
    badge: '步骤 04 / 04',
    shortLabel: '安全退出',
    title: '点软件右上角 ×，标签页自动关闭',
    lead: '计算彻底结束后请先保存成果，再点击远程软件自身右上角的 × 退出，系统将自动注销会话并释放并发名额。',
    tips: [
      {
        icon: 'power',
        title: '自动收尾释放名额',
        description: '退出远程软件主窗口后，门户会自动完成会话回收并关闭标签页，方便其他同事使用资源池。',
        tone: 'success',
      },
      {
        icon: 'clock',
        title: '挂机计算与彻底退出的区别',
        description: '若正在长时间计算，保持软件运行即可；仅当全部计算完成后再点软件右上角 × 结束进程。',
        tone: 'warning',
      },
      {
        icon: 'tab',
        title: '随时在顶栏重温使用引导',
        description: '顶栏「使用引导」会根据你当前所在页面自动定位到最相关的操作章节。',
        tone: 'primary',
      },
    ],
  },
]

const isOpen = ref(false)
const currentStepIndex = ref(0)
const hasSeen = ref(readHasSeen())
const completedSteps = ref<Record<OnboardingStepKey, boolean>>({
  upload: false,
  launch: false,
  'find-drive': false,
  exit: false,
})
const activeLaunchHint = ref<SoftwareLaunchHint | null>(null)
let launchHintTimer: ReturnType<typeof setTimeout> | null = null

function readHasSeen(): boolean {
  try {
    return typeof window !== 'undefined' && window.localStorage.getItem(ONBOARDING_STORAGE_KEY) === '1'
  } catch {
    return false
  }
}

function writeHasSeen(seen: boolean) {
  hasSeen.value = seen
  try {
    if (typeof window === 'undefined') return
    if (seen) {
      window.localStorage.setItem(ONBOARDING_STORAGE_KEY, '1')
    } else {
      window.localStorage.removeItem(ONBOARDING_STORAGE_KEY)
    }
  } catch {
    // ignore storage errors in restricted browsing contexts
  }
}

export function resolveSmartStepForContext(routePath: string, hasWorkspaceFiles = false): number {
  const normalized = routePath || '/'
  if (normalized.startsWith('/my/workspace')) {
    return hasWorkspaceFiles ? 2 : 0
  }
  if (normalized.startsWith('/compute')) {
    return hasWorkspaceFiles ? 1 : 0
  }
  return 0
}

export function buildSoftwareLaunchHint(appName: string): SoftwareLaunchHint {
  const lower = appName.trim().toLowerCase()
  if (lower.includes('fluent') || lower.includes('ansys')) {
    return {
      appName,
      dialogKind: 'fluent_custom',
      headline: `正在启动 ${appName} · 路径提示`,
      detail: '自绘文件对话框请直接选择 U: 盘，或在路径栏粘贴 \\\\tsclient\\UserSpace 读取模型。',
    }
  }
  if (lower.includes('freecad')) {
    return {
      appName,
      dialogKind: 'freecad_qt',
      headline: `正在启动 ${appName} · 路径提示`,
      detail: '打开/保存对话框已默认映射至 U: 盘（个人用户空间），保存后可在门户直接下载或 3D 预览。',
    }
  }
  return {
    appName,
    dialogKind: 'win32_native',
    headline: `正在启动 ${appName} · 路径提示`,
    detail: `请在软件打开/保存窗口选择：此电脑 › ${REMOTE_USER_SPACE_DISPLAY}（或粘贴 \\\\tsclient\\UserSpace）。`,
  }
}

export function notifySoftwareLaunchHint(appName: string) {
  completedSteps.value = { ...completedSteps.value, launch: true }
  activeLaunchHint.value = buildSoftwareLaunchHint(appName)
  if (launchHintTimer) {
    clearTimeout(launchHintTimer)
  }
  launchHintTimer = setTimeout(() => {
    activeLaunchHint.value = null
  }, 9000)
}

export function dismissSoftwareLaunchHint() {
  activeLaunchHint.value = null
  if (launchHintTimer) {
    clearTimeout(launchHintTimer)
    launchHintTimer = null
  }
}

export function markOnboardingMilestone(step: OnboardingStepKey, done = true) {
  completedSteps.value = {
    ...completedSteps.value,
    [step]: done,
  }
}

export function openOnboardingGuide(stepIndex?: number, contextPath?: string) {
  const resolvedIndex =
    typeof stepIndex === 'number'
      ? stepIndex
      : resolveSmartStepForContext(contextPath || '/', completedSteps.value.upload)
  const safeIndex = Math.min(Math.max(0, resolvedIndex), ONBOARDING_STEPS.length - 1)
  currentStepIndex.value = safeIndex
  isOpen.value = true
}

export function closeOnboardingGuide(markAsSeen = true) {
  isOpen.value = false
  if (markAsSeen) {
    writeHasSeen(true)
  }
}

export function goToOnboardingStep(stepIndex: number) {
  currentStepIndex.value = Math.min(Math.max(0, stepIndex), ONBOARDING_STEPS.length - 1)
}

export function nextOnboardingStep() {
  if (currentStepIndex.value < ONBOARDING_STEPS.length - 1) {
    currentStepIndex.value += 1
  } else {
    closeOnboardingGuide(true)
  }
}

export function prevOnboardingStep() {
  if (currentStepIndex.value > 0) {
    currentStepIndex.value -= 1
  }
}

export function maybeAutoOpenOnboardingGuide(routePath: string) {
  const normalized = routePath || '/'
  if (normalized.startsWith('/admin')) {
    return
  }
  if (!readHasSeen()) {
    hasSeen.value = false
    currentStepIndex.value = resolveSmartStepForContext(normalized, completedSteps.value.upload)
    isOpen.value = true
  } else {
    hasSeen.value = true
  }
}

export function syncOnboardingSeenFlag(seen: boolean) {
  writeHasSeen(seen)
}

export function resetOnboardingStateForTests() {
  isOpen.value = false
  currentStepIndex.value = 0
  hasSeen.value = readHasSeen()
  activeLaunchHint.value = null
  completedSteps.value = {
    upload: false,
    launch: false,
    'find-drive': false,
    exit: false,
  }
  if (launchHintTimer) {
    clearTimeout(launchHintTimer)
    launchHintTimer = null
  }
}

export async function copyRemoteUserSpaceUnc(): Promise<boolean> {
  if (typeof navigator !== 'undefined' && navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(REMOTE_USER_SPACE_UNC)
      return true
    } catch {
      // fall through to textarea fallback
    }
  }
  if (typeof document === 'undefined') return false
  try {
    const textarea = document.createElement('textarea')
    textarea.value = REMOTE_USER_SPACE_UNC
    textarea.setAttribute('readonly', '')
    textarea.style.position = 'fixed'
    textarea.style.opacity = '0'
    document.body.appendChild(textarea)
    textarea.select()
    const copied = document.execCommand('copy')
    document.body.removeChild(textarea)
    return copied
  } catch {
    return false
  }
}

export function openGuideForContext(routePath: string, hasWorkspaceFiles = false) {
  openOnboardingGuide(resolveSmartStepForContext(routePath, hasWorkspaceFiles))
}

export function useOnboardingGuide() {
  return {
    isOpen: readonly(isOpen),
    currentStepIndex: readonly(currentStepIndex),
    hasSeen: readonly(hasSeen),
    completedSteps: readonly(completedSteps),
    activeLaunchHint: readonly(activeLaunchHint),
    steps: ONBOARDING_STEPS,
    openGuide: openOnboardingGuide,
    openGuideForContext,
    closeGuide: closeOnboardingGuide,
    goToStep: goToOnboardingStep,
    nextStep: nextOnboardingStep,
    prevStep: prevOnboardingStep,
    maybeAutoOpen: maybeAutoOpenOnboardingGuide,
    setSeen: syncOnboardingSeenFlag,
    markMilestone: markOnboardingMilestone,
    dismissLaunchHint: dismissSoftwareLaunchHint,
  }
}
