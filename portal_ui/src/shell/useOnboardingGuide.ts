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

export const ONBOARDING_STEPS: readonly OnboardingStep[] = [
  {
    key: 'upload',
    badge: 'STEP 01 / 04',
    shortLabel: '上传文件',
    title: '先把模型上传到「用户空间」',
    lead: '启动软件前，在门户中把 CAD / CAE 模型放进你的个人目录，计算结束后再回到这里下载结果。',
    tips: [
      {
        icon: 'upload',
        title: '支持常见工程文件',
        description: '可直接上传 .stp、.dwg、.FCStd、.cas/.dat 等模型，并支持断点续传与实时进度显示。',
        tone: 'primary',
      },
      {
        icon: 'folder',
        title: '建议按目录归档',
        description: '推荐建立 Input、Cases、Output 子目录，方便在远程软件中快速定位输入与结果文件。',
        tone: 'neutral',
      },
      {
        icon: 'shield',
        title: '会话级网络盘映射',
        description: '你的用户空间会在启动软件时自动挂载进远程会话，无需手工输入服务器地址或账号。',
        tone: 'success',
      },
    ],
    ctaLabel: '前往用户空间',
    ctaRoute: '/my/workspace',
  },
  {
    key: 'launch',
    badge: 'STEP 02 / 04',
    shortLabel: '启动软件',
    title: '点击卡片，多软件独立并行',
    lead: '在「商业软件」列表点击任意卡片，系统会在新标签页打开专属远程应用窗口，并自动最大化。',
    tips: [
      {
        icon: 'layers',
        title: '支持同时打开多个软件',
        description: 'AutoCAD、Fluent、FreeCAD 等可同时在多个标签页独立运行，彼此会话互不串台。',
        tone: 'primary',
      },
      {
        icon: 'maximize',
        title: '自动最大化与防闪屏',
        description: '可缩放主窗口打开后会自动铺满画面；若弹窗临时失去焦点，点击弹窗内容即可恢复输入。',
        tone: 'neutral',
      },
      {
        icon: 'spark',
        title: '默认本地工作目录启动',
        description: 'Fluent 等 CAE 软件默认从 C:\\Users\\Public\\Documents 启动，彻底避免 UNC 路径弹窗报错。',
        tone: 'success',
      },
    ],
    ctaLabel: '查看商业软件',
    ctaRoute: '/compute/commercial',
  },
  {
    key: 'find-drive',
    badge: 'STEP 03 / 04',
    shortLabel: '定位共享盘',
    title: '在软件内打开「Workspace 上的 UserSpace」',
    lead: '在软件的「打开 / 保存」对话框里，进入左侧「此电脑」，就能在「重定向的驱动程序和文件夹」下看到你的空间。',
    tips: [
      {
        icon: 'drive',
        title: '唯一共享入口',
        description: '原生对话框路径：此电脑 → 重定向的驱动程序和文件夹 → Workspace 上的 UserSpace；Fluent 等自绘对话框请直接选择 U: 盘，或在地址栏输入 \\\\tsclient\\UserSpace 回车。',
        tone: 'primary',
      },
      {
        icon: 'warning',
        title: '不要只保存在 C: / D: 盘',
        description: '远端本地磁盘上的临时文件不会同步回门户，请务必保存进 UserSpace 方便下载与归档。',
        tone: 'warning',
      },
      {
        icon: 'copy',
        title: '为什么显示这个名称？',
        description: '“Workspace 上的 …” 是 Windows 对远程盘的固定格式；共享名使用纯英文 UserSpace 可避免部分软件路径乱码。',
        tone: 'neutral',
      },
    ],
    note: '提示：如需在软件地址栏直接跳转，可复制下方 UNC 路径粘贴后回车。',
  },
  {
    key: 'exit',
    badge: 'STEP 04 / 04',
    shortLabel: '安全退出',
    title: '点软件右上角 ×，标签页自动关闭',
    lead: '使用完毕后请先保存文件，再点击软件自身右上角的 × 正常退出，门户会自动完成会话回收并关闭标签页。',
    tips: [
      {
        icon: 'power',
        title: '约 6–8 秒自动收尾',
        description: '关闭软件主窗口后，后台会自动注销会话并通知当前浏览器标签页退出，无需手动停留在黑屏页面。',
        tone: 'success',
      },
      {
        icon: 'clock',
        title: '直接关标签页的注意事项',
        description: '若未退出软件就直接关闭浏览器标签页，远端会话会保留约 60 秒；期间立刻打开其他软件可能会重连到旧会话。',
        tone: 'warning',
      },
      {
        icon: 'tab',
        title: '随时可再次查看本引导',
        description: '后续在右上角点击「使用引导」，或点击软件列表/用户空间的快捷提示，均可随时重温。',
        tone: 'primary',
      },
    ],
  },
]

const isOpen = ref(false)
const currentStepIndex = ref(0)
const hasSeen = ref(readHasSeen())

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

export function openOnboardingGuide(stepIndex = 0) {
  const safeIndex = Math.min(Math.max(0, stepIndex), ONBOARDING_STEPS.length - 1)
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
    currentStepIndex.value = 0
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

export function useOnboardingGuide() {
  return {
    isOpen: readonly(isOpen),
    currentStepIndex: readonly(currentStepIndex),
    hasSeen: readonly(hasSeen),
    steps: ONBOARDING_STEPS,
    openGuide: openOnboardingGuide,
    closeGuide: closeOnboardingGuide,
    goToStep: goToOnboardingStep,
    nextStep: nextOnboardingStep,
    prevStep: prevOnboardingStep,
    maybeAutoOpen: maybeAutoOpenOnboardingGuide,
    setSeen: syncOnboardingSeenFlag,
  }
}
