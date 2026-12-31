<template>
  <Teleport to="body">
    <!-- 场景感知软件启动微提示（非阻塞浅色工业风 Toast） -->
    <aside
      v-if="activeLaunchHint"
      class="launch-hint-toast"
      role="status"
      aria-live="polite"
      data-testid="software-launch-hint"
    >
      <div class="launch-hint-toast__head">
        <strong>{{ activeLaunchHint.headline }}</strong>
        <button
          type="button"
          class="launch-hint-toast__close"
          aria-label="关闭启动提示"
          @click="dismissLaunchHint"
        >
          ×
        </button>
      </div>
      <p>{{ activeLaunchHint.detail }}</p>
      <div class="launch-hint-toast__actions">
        <button type="button" class="ui-btn launch-hint-toast__btn" @click="handleCopyUnc">
          {{ copied ? '已复制 \\\\tsclient\\UserSpace' : '复制共享路径' }}
        </button>
        <button type="button" class="ui-btn ui-btn--ghost launch-hint-toast__btn" @click="openGuide(2)">
          查看图示
        </button>
      </div>
    </aside>

    <!-- 工程技术手册风格新手引导（浅色纸面 + 真实 Windows 线框，零霓虹光斑） -->
    <div
      v-if="isOpen"
      class="guide-overlay"
      role="dialog"
      aria-modal="true"
      aria-labelledby="portal-guide-title"
      data-testid="onboarding-guide-modal"
      @click.self="handleClose"
    >
      <div class="guide-dialog">
        <!-- 左侧：浅色工程图纸线框示意图 -->
        <aside class="guide-stage" aria-hidden="true">
          <div class="guide-stage__top">
            <span class="guide-stage__badge">{{ activeStep.badge }}</span>
            <span class="guide-stage__brand">南钢仿真云 · 操作手册</span>
          </div>

          <div class="guide-stage__canvas">
            <!-- 步骤 1：用户空间目录线框 -->
            <div v-if="activeStep.key === 'upload'" class="win-frame">
              <div class="win-frame__bar">
                <span class="win-frame__title">用户空间 · /my/workspace</span>
                <span class="win-frame__quota ui-tabular">2.4 / 50 GB</span>
                <span class="win-frame__ctrls">─ □ ×</span>
              </div>
              <div class="win-frame__body">
                <div class="wire-row">
                  <span class="wire-tag wire-tag--dir">DIR</span>
                  <span class="wire-row__name">Input</span>
                  <span class="wire-row__meta">模型与网格输入</span>
                </div>
                <div class="wire-row">
                  <span class="wire-tag wire-tag--dir">DIR</span>
                  <span class="wire-row__name">Cases</span>
                  <span class="wire-row__meta">仿真算例工程</span>
                </div>
                <div class="wire-row">
                  <span class="wire-tag wire-tag--out">DIR</span>
                  <span class="wire-row__name">Output</span>
                  <span class="wire-row__meta">求解输出与 3D 预览</span>
                </div>
                <div class="wire-upload">
                  <div class="wire-upload__row">
                    <strong>Schenkel.stp</strong>
                    <span class="wire-upload__status">已上传并同步</span>
                  </div>
                  <div class="wire-progress"><div class="wire-progress__bar" /></div>
                  <small>自动映射至远程会话个人盘，支持断点续传</small>
                </div>
              </div>
            </div>

            <!-- 步骤 2：多标签仿真工作台线框 -->
            <div v-else-if="activeStep.key === 'launch'" class="win-frame">
              <div class="win-frame__bar">
                <span class="win-frame__title">仿真工作台 · 多会话并行</span>
                <span class="win-frame__ctrls">─ □ ×</span>
              </div>
              <div class="win-frame__tabs">
                <span class="win-tab win-tab--active">AutoCAD 2025</span>
                <span class="win-tab">Fluent 2021 R1</span>
                <span class="win-tab">FreeCAD</span>
              </div>
              <div class="win-frame__body">
                <div class="wire-app wire-app--active">
                  <div>
                    <strong>Fluent 2021 R1</strong>
                    <small>本地工作目录启动 · 长时挂机保护开启</small>
                  </div>
                  <span class="wire-pill wire-pill--ok">运行中</span>
                </div>
                <div class="wire-app">
                  <div>
                    <strong>AutoCAD 2025</strong>
                    <small>独立会话标签 · 支持直接 Ctrl+V</small>
                  </div>
                  <span class="wire-pill">可用</span>
                </div>
                <div class="wire-note">
                  同账号多标签共享会话令牌，同时开启多款软件互不踢下线。
                </div>
              </div>
            </div>

            <!-- 步骤 3：真实 Windows Server 资源管理器定位 UserSpace -->
            <div v-else-if="activeStep.key === 'find-drive'" class="win-frame">
              <div class="win-frame__bar">
                <span class="win-frame__title">打开文件 · 此电脑</span>
                <span class="win-frame__ctrls">─ □ ×</span>
              </div>
              <div class="win-addr">
                <span>此电脑</span>
                <span>›</span>
                <strong>重定向的驱动程序和文件夹</strong>
              </div>
              <div class="win-explorer">
                <div class="win-explorer__nav">
                  <div>文档</div>
                  <div>下载</div>
                  <div class="win-explorer__nav--active">此电脑</div>
                </div>
                <div class="win-explorer__main">
                  <div class="win-group">设备和驱动器 (2)</div>
                  <div class="win-local-row">
                    <span>本地磁盘 (C:)</span>
                    <span>临时盘 (D:)</span>
                  </div>
                  <div class="win-group win-group--focus">重定向的驱动程序和文件夹 (1)</div>
                  <div class="win-target">
                    <span class="win-target__badge">推荐</span>
                    <div>
                      <strong>{{ REMOTE_USER_SPACE_DISPLAY }}</strong>
                      <small>与门户「用户空间」实时同步 · 自绘软件选 U:</small>
                    </div>
                  </div>
                </div>
              </div>
              <div class="win-unc-bar">
                <span>UNC 路径</span>
                <code>{{ REMOTE_USER_SPACE_UNC }}</code>
              </div>
            </div>

            <!-- 步骤 4：规范退出时间线 -->
            <div v-else class="win-frame">
              <div class="win-frame__bar">
                <span class="win-frame__title">RemoteApp 会话收尾流程</span>
                <span class="win-frame__ctrls">─ □ ×</span>
              </div>
              <div class="win-frame__body">
                <div class="wire-step">
                  <span class="wire-step__num">1</span>
                  <div>
                    <strong>保存文件至 UserSpace / U: 后，点软件右上角 ×</strong>
                    <small>确保算例成果完整写入个人空间</small>
                  </div>
                </div>
                <div class="wire-step">
                  <span class="wire-step__num">2</span>
                  <div>
                    <strong>后台自动注销远端会话并释放并发名额</strong>
                    <small>资源池自动放行下一位排队工程师</small>
                  </div>
                </div>
                <div class="wire-step wire-step--done">
                  <span class="wire-step__num">✓</span>
                  <div>
                    <strong>浏览器标签页约 6–8 秒自动关闭</strong>
                    <small>长时仿真挂机期间请保持软件运行，切勿误点 ×</small>
                  </div>
                </div>
              </div>
            </div>
          </div>

          <div class="guide-stage__footer">
            <span>快捷键：← / → 切换步骤，Esc 关闭指南</span>
          </div>
        </aside>

        <!-- 右侧：结构化步骤内容与状态感知检查项 -->
        <section class="guide-content">
          <header class="guide-content__top">
            <div class="guide-content__meta">
              <span class="guide-pill">使用引导</span>
              <span class="guide-step-counter ui-tabular">{{ currentStepIndex + 1 }} / {{ steps.length }}</span>
              <span v-if="contextBadge" class="guide-context-chip">{{ contextBadge }}</span>
            </div>
            <button
              type="button"
              class="guide-close-btn"
              aria-label="关闭引导"
              data-testid="onboarding-close-btn"
              @click="handleClose"
            >
              ×
            </button>
          </header>

          <nav class="guide-rail" aria-label="引导步骤">
            <button
              v-for="(step, idx) in steps"
              :key="step.key"
              type="button"
              class="guide-rail__item"
              :class="{
                'guide-rail__item--active': idx === currentStepIndex,
                'guide-rail__item--done': idx < currentStepIndex || completedSteps[step.key],
              }"
              :data-testid="`onboarding-step-tab-${idx}`"
              @click="goToStep(idx)"
            >
              <span class="guide-rail__bar" />
              <span class="guide-rail__label">
                {{ completedSteps[step.key] ? '✓ ' : '' }}{{ step.shortLabel }}
              </span>
            </button>
          </nav>

          <div class="guide-body">
            <h2 id="portal-guide-title" class="guide-title">{{ activeStep.title }}</h2>
            <p class="guide-lead">{{ activeStep.lead }}</p>

            <ul class="guide-tips">
              <li v-for="tip in activeStep.tips" :key="tip.title" class="guide-tip">
                <span class="guide-tip__marker" :class="`guide-tip__marker--${tip.tone || 'neutral'}`" aria-hidden="true" />
                <div class="guide-tip__copy">
                  <strong>{{ tip.title }}</strong>
                  <p>{{ tip.description }}</p>
                </div>
              </li>
            </ul>

            <div v-if="activeStep.key === 'find-drive'" class="guide-copy-box">
              <div class="guide-copy-box__info">
                <span class="guide-copy-box__label">快速复制共享路径</span>
                <code>{{ REMOTE_USER_SPACE_UNC }}</code>
              </div>
              <button
                type="button"
                class="ui-btn"
                :class="{ 'guide-copy-btn--copied': copied }"
                data-testid="onboarding-copy-unc"
                @click="handleCopyUnc"
              >
                {{ copied ? '已复制' : '复制路径' }}
              </button>
            </div>

            <button
              v-if="activeStep.ctaLabel && activeStep.ctaRoute"
              type="button"
              class="guide-quick-link"
              @click="handleJump(activeStep.ctaRoute)"
            >
              {{ activeStep.ctaLabel }} →
            </button>
          </div>

          <footer class="guide-footer">
            <label class="guide-checkbox">
              <input v-model="dontAutoOpen" type="checkbox" />
              <span>不再自动弹出</span>
            </label>

            <div class="guide-footer__actions">
              <button
                v-if="currentStepIndex > 0"
                type="button"
                class="ui-btn"
                data-testid="onboarding-prev-btn"
                @click="prevStep"
              >
                上一步
              </button>
              <button
                type="button"
                class="ui-btn ui-btn--primary"
                data-testid="onboarding-next-btn"
                @click="handlePrimaryAction"
              >
                {{ isLastStep ? '完成并开始使用' : '下一步 →' }}
              </button>
            </div>
          </footer>
        </section>
      </div>
    </div>
  </Teleport>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import {
  copyRemoteUserSpaceUnc,
  REMOTE_USER_SPACE_DISPLAY,
  REMOTE_USER_SPACE_UNC,
  useOnboardingGuide,
} from '@/shell/useOnboardingGuide'

const route = useRoute()
const router = useRouter()
const {
  isOpen,
  currentStepIndex,
  completedSteps,
  activeLaunchHint,
  steps,
  openGuide,
  closeGuide,
  goToStep,
  nextStep,
  prevStep,
  setSeen,
  dismissLaunchHint,
} = useOnboardingGuide()

const dontAutoOpen = ref(true)
const copied = ref(false)
let copyResetTimer: ReturnType<typeof setTimeout> | null = null

const activeStep = computed(() => steps[currentStepIndex.value] ?? steps[0])
const isLastStep = computed(() => currentStepIndex.value === steps.length - 1)
const contextBadge = computed(() => {
  if (route.path.startsWith('/my/workspace')) return '当前场景：用户空间'
  if (route.path.startsWith('/my/bookings')) return '当前场景：资源预约'
  if (route.path.startsWith('/compute')) return '当前场景：仿真工作台'
  return ''
})

function handleClose() {
  closeGuide(dontAutoOpen.value)
}

function handlePrimaryAction() {
  if (isLastStep.value) {
    closeGuide(dontAutoOpen.value)
  } else {
    nextStep()
  }
}

async function handleJump(targetRoute: string) {
  closeGuide(dontAutoOpen.value)
  await router.push(targetRoute)
}

async function handleCopyUnc() {
  const ok = await copyRemoteUserSpaceUnc()
  if (ok) {
    copied.value = true
    if (copyResetTimer) clearTimeout(copyResetTimer)
    copyResetTimer = setTimeout(() => {
      copied.value = false
    }, 1800)
  }
}

function handleKeydown(event: KeyboardEvent) {
  if (!isOpen.value) return
  if (event.key === 'Escape') {
    event.preventDefault()
    handleClose()
  } else if (event.key === 'ArrowRight') {
    event.preventDefault()
    if (!isLastStep.value) nextStep()
  } else if (event.key === 'ArrowLeft') {
    event.preventDefault()
    if (currentStepIndex.value > 0) prevStep()
  }
}

watch(isOpen, (open) => {
  if (open) {
    dontAutoOpen.value = true
    copied.value = false
  }
})

watch(dontAutoOpen, (checked) => {
  if (!isOpen.value) {
    setSeen(checked)
  }
})

onMounted(() => {
  window.addEventListener('keydown', handleKeydown)
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', handleKeydown)
  if (copyResetTimer) clearTimeout(copyResetTimer)
})
</script>

<style scoped>
/* 非阻塞软件启动微提示（浅色工业卡片） */
.launch-hint-toast {
  position: fixed;
  right: 22px;
  bottom: 22px;
  z-index: 1100;
  width: min(380px, calc(100vw - 32px));
  display: grid;
  gap: 8px;
  padding: 14px 16px;
  border-radius: var(--portal-radius-lg);
  border: 1px solid var(--portal-primary-border);
  border-left: 4px solid var(--portal-primary);
  background: var(--portal-surface);
  color: var(--portal-ink);
  box-shadow: var(--portal-shadow-dialog);
}

.launch-hint-toast__head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  font-size: 13.5px;
}

.launch-hint-toast__close {
  width: 24px;
  height: 24px;
  border: 1px solid var(--portal-border);
  border-radius: var(--portal-radius-sm);
  background: var(--portal-surface-subtle);
  color: var(--portal-body);
  cursor: pointer;
}

.launch-hint-toast p {
  margin: 0;
  font-size: 12.5px;
  color: var(--portal-body);
  line-height: 1.5;
}

.launch-hint-toast__actions {
  display: flex;
  gap: 8px;
}

.launch-hint-toast__btn {
  min-height: 30px;
  padding: 0 10px;
  font-size: 12px;
}

/* 引导主弹窗：克制浅色工业图纸风格，无霓虹光斑、无 AI 紫青渐变 */
.guide-overlay {
  position: fixed;
  inset: 0;
  z-index: 1200;
  display: grid;
  place-items: center;
  padding: 20px;
  background: rgba(15, 23, 42, 0.42);
  backdrop-filter: blur(3px);
}

.guide-dialog {
  width: min(980px, 100%);
  min-height: min(600px, calc(100dvh - 40px));
  max-height: calc(100dvh - 40px);
  display: grid;
  grid-template-columns: minmax(0, 0.98fr) minmax(0, 1.06fr);
  overflow: hidden;
  border-radius: var(--portal-radius-xl);
  border: 1px solid var(--portal-border-strong);
  background: var(--portal-surface);
  box-shadow: var(--portal-shadow-dialog);
}

.guide-stage {
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  padding: 22px 24px;
  background: var(--portal-surface-subtle);
  border-right: 1px solid var(--portal-border);
  color: var(--portal-ink);
}

.guide-stage__top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.guide-stage__badge {
  padding: 3px 9px;
  border-radius: var(--portal-radius-sm);
  border: 1px solid var(--portal-primary-border);
  background: var(--portal-primary-soft);
  color: var(--portal-primary);
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.04em;
}

.guide-stage__brand {
  color: var(--portal-muted);
  font-size: 12px;
  font-weight: 600;
}

.guide-stage__canvas {
  display: grid;
  align-items: center;
  padding: 18px 0;
}

.guide-stage__footer {
  color: var(--portal-muted);
  font-size: 12px;
}

/* 真实 Windows 线框示意组件 */
.win-frame {
  overflow: hidden;
  border-radius: var(--portal-radius-md);
  border: 1px solid var(--portal-border-strong);
  background: var(--portal-surface);
  box-shadow: var(--portal-shadow-soft);
}

.win-frame__bar {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 9px 12px;
  border-bottom: 1px solid var(--portal-border);
  background: var(--portal-surface-soft);
  font-size: 12px;
}

.win-frame__title {
  flex: 1;
  font-weight: 700;
  color: var(--portal-ink);
}

.win-frame__quota {
  padding: 2px 7px;
  border-radius: 4px;
  background: var(--portal-surface);
  border: 1px solid var(--portal-border);
  color: var(--portal-primary);
  font-size: 11px;
  font-weight: 600;
}

.win-frame__ctrls {
  font-family: var(--portal-font-mono);
  color: var(--portal-muted);
  letter-spacing: 0.14em;
  font-size: 11px;
}

.win-frame__tabs {
  display: flex;
  gap: 2px;
  padding: 6px 10px 0;
  border-bottom: 1px solid var(--portal-border);
  background: var(--portal-surface-subtle);
}

.win-tab {
  padding: 6px 10px;
  border-radius: 6px 6px 0 0;
  font-size: 11.5px;
  color: var(--portal-muted);
}

.win-tab--active {
  background: var(--portal-surface);
  color: var(--portal-primary);
  font-weight: 700;
  border: 1px solid var(--portal-border);
  border-bottom-color: var(--portal-surface);
  margin-bottom: -1px;
}

.win-frame__body {
  padding: 14px;
  display: grid;
  gap: 8px;
}

.wire-row {
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 8px 10px;
  border: 1px solid var(--portal-border);
  border-radius: var(--portal-radius-sm);
  background: var(--portal-surface-subtle);
  font-size: 12.5px;
}

.wire-tag {
  padding: 1px 5px;
  border-radius: 4px;
  font-family: var(--portal-font-mono);
  font-size: 10px;
  font-weight: 700;
}

.wire-tag--dir {
  background: var(--portal-primary-soft);
  color: var(--portal-primary);
  border: 1px solid var(--portal-primary-border);
}

.wire-tag--out {
  background: var(--portal-success-surface);
  color: var(--portal-success);
  border: 1px solid var(--portal-success-border);
}

.wire-row__name {
  flex: 1;
  font-weight: 700;
  color: var(--portal-ink);
}

.wire-row__meta {
  font-size: 11.5px;
  color: var(--portal-muted);
}

.wire-upload {
  margin-top: 4px;
  padding: 10px 12px;
  border-radius: var(--portal-radius-sm);
  border: 1px solid var(--portal-primary-border);
  background: var(--portal-primary-soft);
  display: grid;
  gap: 6px;
}

.wire-upload__row {
  display: flex;
  justify-content: space-between;
  font-size: 12px;
}

.wire-upload__status {
  color: var(--portal-success);
  font-weight: 700;
}

.wire-progress {
  height: 5px;
  border-radius: 999px;
  background: #dbe3ee;
  overflow: hidden;
}

.wire-progress__bar {
  width: 100%;
  height: 100%;
  background: var(--portal-primary);
}

.wire-upload small {
  font-size: 11px;
  color: var(--portal-body);
}

.wire-app {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  padding: 10px 12px;
  border-radius: var(--portal-radius-sm);
  border: 1px solid var(--portal-border);
  background: var(--portal-surface-subtle);
}

.wire-app--active {
  border-color: var(--portal-primary-border);
  background: var(--portal-primary-soft);
}

.wire-app strong {
  display: block;
  font-size: 12.5px;
}

.wire-app small {
  font-size: 11px;
  color: var(--portal-muted);
}

.wire-pill {
  padding: 2px 8px;
  border-radius: 4px;
  border: 1px solid var(--portal-border);
  background: var(--portal-surface);
  color: var(--portal-body);
  font-size: 11px;
  font-weight: 700;
}

.wire-pill--ok {
  border-color: var(--portal-success-border);
  background: var(--portal-success-surface);
  color: var(--portal-success);
}

.wire-note {
  padding: 8px 10px;
  border-radius: var(--portal-radius-sm);
  background: var(--portal-surface-soft);
  color: var(--portal-body);
  font-size: 11.5px;
}

.win-addr {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 7px 12px;
  border-bottom: 1px solid var(--portal-border);
  background: var(--portal-surface-subtle);
  font-size: 11.5px;
  color: var(--portal-body);
}

.win-explorer {
  display: grid;
  grid-template-columns: 82px minmax(0, 1fr);
}

.win-explorer__nav {
  padding: 10px 8px;
  border-right: 1px solid var(--portal-border);
  background: var(--portal-surface-subtle);
  display: grid;
  align-content: start;
  gap: 4px;
  font-size: 11.5px;
  color: var(--portal-muted);
}

.win-explorer__nav--active {
  padding: 4px 6px;
  border-radius: 4px;
  background: var(--portal-primary-soft);
  color: var(--portal-primary);
  font-weight: 700;
}

.win-explorer__main {
  padding: 10px 12px;
  display: grid;
  gap: 8px;
}

.win-group {
  font-size: 11px;
  font-weight: 700;
  color: var(--portal-muted);
}

.win-group--focus {
  color: var(--portal-primary);
}

.win-local-row {
  display: flex;
  gap: 8px;
  font-size: 11.5px;
  color: var(--portal-muted);
}

.win-local-row span {
  padding: 4px 8px;
  border-radius: 4px;
  border: 1px solid var(--portal-border);
  background: var(--portal-surface-subtle);
}

.win-target {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 9px 10px;
  border-radius: var(--portal-radius-sm);
  border: 1.5px solid var(--portal-primary);
  background: var(--portal-primary-soft);
}

.win-target__badge {
  padding: 2px 6px;
  border-radius: 4px;
  background: var(--portal-primary);
  color: #ffffff;
  font-size: 10px;
  font-weight: 700;
  flex-shrink: 0;
}

.win-target strong {
  display: block;
  font-size: 12.5px;
  color: var(--portal-ink);
}

.win-target small {
  font-size: 11px;
  color: var(--portal-body);
}

.win-unc-bar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 8px 12px;
  border-top: 1px solid var(--portal-border);
  background: var(--portal-surface-soft);
  font-size: 11.5px;
  color: var(--portal-body);
}

.wire-step {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 10px;
  border-radius: var(--portal-radius-sm);
  border: 1px solid var(--portal-border);
  background: var(--portal-surface-subtle);
}

.wire-step--done {
  border-color: var(--portal-success-border);
  background: var(--portal-success-surface);
}

.wire-step__num {
  display: grid;
  place-items: center;
  width: 22px;
  height: 22px;
  border-radius: 4px;
  background: var(--portal-primary);
  color: #ffffff;
  font-size: 11.5px;
  font-weight: 700;
  flex-shrink: 0;
}

.wire-step--done .wire-step__num {
  background: var(--portal-success);
}

.wire-step strong {
  display: block;
  font-size: 12.5px;
}

.wire-step small {
  font-size: 11.5px;
  color: var(--portal-body);
}

/* 右侧内容区 */
.guide-content {
  display: grid;
  grid-template-rows: auto auto minmax(0, 1fr) auto;
  padding: 22px 24px;
  background: var(--portal-surface);
}

.guide-content__top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
}

.guide-content__meta {
  display: flex;
  align-items: center;
  gap: 8px;
}

.guide-pill {
  padding: 3px 8px;
  border-radius: var(--portal-radius-sm);
  background: var(--portal-surface-soft);
  color: var(--portal-ink);
  font-size: 12px;
  font-weight: 700;
}

.guide-step-counter {
  font-size: 12px;
  color: var(--portal-muted);
  font-weight: 600;
}

.guide-context-chip {
  padding: 2px 8px;
  border-radius: var(--portal-radius-sm);
  border: 1px solid var(--portal-primary-border);
  background: var(--portal-primary-soft);
  color: var(--portal-primary);
  font-size: 11.5px;
  font-weight: 600;
}

.guide-close-btn {
  width: 32px;
  height: 32px;
  border: 1px solid var(--portal-border);
  border-radius: var(--portal-radius-sm);
  background: var(--portal-surface);
  color: var(--portal-body);
  font-size: 18px;
  cursor: pointer;
}

.guide-rail {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 8px;
  margin: 14px 0 18px;
}

.guide-rail__item {
  display: grid;
  gap: 6px;
  padding: 0;
  border: none;
  background: transparent;
  text-align: left;
  cursor: pointer;
}

.guide-rail__bar {
  height: 4px;
  border-radius: 2px;
  background: var(--portal-border);
}

.guide-rail__item--done .guide-rail__bar {
  background: var(--portal-success);
}

.guide-rail__item--active .guide-rail__bar {
  background: var(--portal-primary);
}

.guide-rail__label {
  font-size: 12px;
  font-weight: 600;
  color: var(--portal-muted);
}

.guide-rail__item--active .guide-rail__label {
  color: var(--portal-primary);
}

.guide-body {
  overflow-y: auto;
  display: grid;
  align-content: start;
  gap: 14px;
}

.guide-title {
  margin: 0;
  font-size: 20px;
  font-weight: 700;
  color: var(--portal-ink);
}

.guide-lead {
  margin: 0;
  font-size: 13.5px;
  color: var(--portal-body);
  line-height: 1.6;
}

.guide-tips {
  list-style: none;
  margin: 0;
  padding: 0;
  display: grid;
  gap: 10px;
}

.guide-tip {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 11px 12px;
  border-radius: var(--portal-radius-md);
  border: 1px solid var(--portal-border);
  background: var(--portal-surface-subtle);
}

.guide-tip__marker {
  width: 8px;
  height: 8px;
  margin-top: 6px;
  border-radius: 2px;
  background: var(--portal-muted);
  flex-shrink: 0;
}

.guide-tip__marker--primary {
  background: var(--portal-primary);
}

.guide-tip__marker--success {
  background: var(--portal-success);
}

.guide-tip__marker--warning {
  background: var(--portal-warning);
}

.guide-tip__copy strong {
  display: block;
  font-size: 13.5px;
  color: var(--portal-ink);
}

.guide-tip__copy p {
  margin: 3px 0 0;
  font-size: 12.5px;
  color: var(--portal-body);
  line-height: 1.55;
}

.guide-copy-box {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  padding: 10px 12px;
  border-radius: var(--portal-radius-md);
  border: 1px solid var(--portal-primary-border);
  background: var(--portal-primary-soft);
}

.guide-copy-box__info {
  display: grid;
  gap: 2px;
}

.guide-copy-box__label {
  font-size: 11px;
  color: var(--portal-muted);
}

.guide-copy-box code {
  font-size: 13px;
  font-weight: 700;
  color: var(--portal-ink);
}

.guide-copy-btn--copied {
  border-color: var(--portal-success-border);
  background: var(--portal-success-surface);
  color: var(--portal-success);
}

.guide-quick-link {
  width: fit-content;
  padding: 0;
  border: none;
  background: transparent;
  color: var(--portal-primary);
  font-size: 13px;
  font-weight: 700;
  cursor: pointer;
}

.guide-quick-link:hover {
  text-decoration: underline;
}

.guide-footer {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  padding-top: 14px;
  margin-top: 12px;
  border-top: 1px solid var(--portal-border);
}

.guide-checkbox {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  color: var(--portal-body);
  cursor: pointer;
}

.guide-footer__actions {
  display: flex;
  gap: 8px;
}

@media (max-width: 820px) {
  .guide-dialog {
    grid-template-columns: 1fr;
  }

  .guide-stage {
    display: none;
  }
}
</style>
