<template>
  <Teleport to="body">
    <Transition name="guide-backdrop">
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
          <!-- Left visual stage -->
          <aside class="guide-stage" aria-hidden="true">
            <div class="guide-stage__glow guide-stage__glow--top" />
            <div class="guide-stage__glow guide-stage__glow--bottom" />
            <div class="guide-stage__grid" />

            <div class="guide-stage__top">
              <span class="guide-stage__badge">{{ activeStep.badge }}</span>
              <span class="guide-stage__brand">南钢仿真云 · 快速上手</span>
            </div>

            <div class="guide-stage__canvas">
              <Transition name="stage-swap" mode="out-in">
                <!-- Step 1: Workspace upload mockup -->
                <div v-if="activeStep.key === 'upload'" key="upload" class="mockup-card">
                  <div class="mockup-winbar">
                    <span class="dot dot--red" />
                    <span class="dot dot--amber" />
                    <span class="dot dot--green" />
                    <span class="mockup-winbar__title">用户空间 · /my/workspace</span>
                    <span class="mockup-quota">2.4 / 50 GB</span>
                  </div>
                  <div class="mockup-body mockup-body--files">
                    <div class="mockup-file-row">
                      <span class="file-icon file-icon--dir">
                        <svg viewBox="0 0 20 20" fill="none"><path d="M2.5 5.5A1.5 1.5 0 0 1 4 4h4l1.6 2H16a1.5 1.5 0 0 1 1.5 1.5v7A1.5 1.5 0 0 1 16 16H4a1.5 1.5 0 0 1-1.5-1.5v-9Z" fill="currentColor"/></svg>
                      </span>
                      <span class="mockup-file-name">Input</span>
                      <span class="mockup-file-meta">模型输入</span>
                    </div>
                    <div class="mockup-file-row">
                      <span class="file-icon file-icon--dir">
                        <svg viewBox="0 0 20 20" fill="none"><path d="M2.5 5.5A1.5 1.5 0 0 1 4 4h4l1.6 2H16a1.5 1.5 0 0 1 1.5 1.5v7A1.5 1.5 0 0 1 16 16H4a1.5 1.5 0 0 1-1.5-1.5v-9Z" fill="currentColor"/></svg>
                      </span>
                      <span class="mockup-file-name">Cases</span>
                      <span class="mockup-file-meta">算例工程</span>
                    </div>
                    <div class="mockup-file-row">
                      <span class="file-icon file-icon--dir file-icon--out">
                        <svg viewBox="0 0 20 20" fill="none"><path d="M2.5 5.5A1.5 1.5 0 0 1 4 4h4l1.6 2H16a1.5 1.5 0 0 1 1.5 1.5v7A1.5 1.5 0 0 1 16 16H4a1.5 1.5 0 0 1-1.5-1.5v-9Z" fill="currentColor"/></svg>
                      </span>
                      <span class="mockup-file-name">Output</span>
                      <span class="mockup-file-meta">导出结果</span>
                    </div>
                    <div class="mockup-upload-float">
                      <div class="mockup-upload-float__top">
                        <span>Schenkel.stp</span>
                        <span class="mockup-upload-float__ok">已就绪</span>
                      </div>
                      <div class="mockup-progress">
                        <div class="mockup-progress__fill" />
                      </div>
                      <div class="mockup-upload-float__meta">
                        <span>自动映射至远程会话</span>
                        <span>100%</span>
                      </div>
                    </div>
                  </div>
                </div>

                <!-- Step 2: Launch multi-session mockup -->
                <div v-else-if="activeStep.key === 'launch'" key="launch" class="mockup-card">
                  <div class="mockup-tabs">
                    <span class="mockup-tab mockup-tab--active">AutoCAD 2025</span>
                    <span class="mockup-tab">Fluent 2021 R1</span>
                    <span class="mockup-tab">FreeCAD</span>
                  </div>
                  <div class="mockup-body mockup-body--apps">
                    <div class="mockup-app-card mockup-app-card--primary">
                      <div class="mockup-app-card__head">
                        <span class="app-glyph app-glyph--cad">A</span>
                        <div>
                          <strong>AutoCAD 2025</strong>
                          <small>独立会话 · 自动最大化</small>
                        </div>
                        <span class="pill-ok">可用</span>
                      </div>
                      <div class="mockup-app-card__meta">
                        <span>运行 1 / 3</span>
                        <span>Server 2022</span>
                      </div>
                    </div>
                    <div class="mockup-app-card">
                      <div class="mockup-app-card__head">
                        <span class="app-glyph app-glyph--cfd">F</span>
                        <div>
                          <strong>Fluent 2021 R1</strong>
                          <small>无 UNC 路径报错弹窗</small>
                        </div>
                        <span class="pill-ok">可用</span>
                      </div>
                      <div class="mockup-app-card__meta">
                        <span>运行 1 / 3</span>
                        <span>多会话隔离</span>
                      </div>
                    </div>
                    <div class="mockup-flow-pill">
                      <span class="pulse-dot" />
                      <span>多个应用标签页可同时打开、互不串台</span>
                    </div>
                  </div>
                </div>

                <!-- Step 3: Windows Explorer Redirected Drive highlight -->
                <div v-else-if="activeStep.key === 'find-drive'" key="find-drive" class="mockup-card mockup-card--explorer">
                  <div class="explorer-titlebar">
                    <svg class="explorer-ico" viewBox="0 0 20 20" fill="none">
                      <rect x="2" y="3" width="16" height="12" rx="1.8" stroke="currentColor" stroke-width="1.6"/>
                      <path d="M7 17h6M10 15v2" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/>
                    </svg>
                    <span>打开文件 · 此电脑</span>
                    <span class="explorer-win-btns">─ □ ×</span>
                  </div>
                  <div class="explorer-addr">
                    <span class="explorer-addr__crumb">此电脑</span>
                    <span class="explorer-addr__sep">›</span>
                    <span class="explorer-addr__hint">重定向的驱动程序和文件夹</span>
                  </div>
                  <div class="explorer-layout">
                    <div class="explorer-nav">
                      <div class="explorer-nav__item">下载</div>
                      <div class="explorer-nav__item">文档</div>
                      <div class="explorer-nav__item explorer-nav__item--active">此电脑</div>
                    </div>
                    <div class="explorer-content">
                      <div class="explorer-group-label">设备和驱动器 (2)</div>
                      <div class="explorer-drive-muted">
                        <span class="drive-mini drive-mini--local">C:</span>
                        <span class="drive-mini drive-mini--local">D:</span>
                        <span class="explorer-drive-note">远端临时盘</span>
                      </div>
                      <div class="explorer-group-label explorer-group-label--accent">重定向的驱动程序和文件夹 (1)</div>
                      <div class="explorer-target-drive">
                        <span class="explorer-target-pointer">选这里</span>
                        <span class="drive-icon-rdp">
                          <svg viewBox="0 0 28 24" fill="none">
                            <rect x="2" y="10" width="24" height="10" rx="2.5" fill="#dce7ff" stroke="#0052ff" stroke-width="1.6"/>
                            <path d="M6 15h6" stroke="#0052ff" stroke-width="1.8" stroke-linecap="round"/>
                            <circle cx="20.5" cy="15" r="1.5" fill="#05b169"/>
                            <circle cx="14" cy="6.5" r="5" fill="#05b169"/>
                            <path d="M12.2 4.8 14.3 6.5l-2.1 1.7M15.8 4.8 13.7 6.5l2.1 1.7" stroke="#fff" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"/>
                          </svg>
                        </span>
                        <div class="explorer-target-text">
                          <strong>{{ REMOTE_USER_SPACE_DISPLAY }}</strong>
                          <span>与门户「用户空间」实时同步</span>
                        </div>
                      </div>
                    </div>
                  </div>
                  <div class="explorer-unc-chip">
                    <span class="explorer-unc-chip__k">UNC 直达</span>
                    <code>{{ REMOTE_USER_SPACE_UNC }}</code>
                  </div>
                </div>

                <!-- Step 4: Exit and auto-close timeline -->
                <div v-else key="exit" class="mockup-card">
                  <div class="mockup-winbar">
                    <span class="dot dot--red" />
                    <span class="dot dot--amber" />
                    <span class="dot dot--green" />
                    <span class="mockup-winbar__title">RemoteApp 会话收尾</span>
                    <span class="mockup-winbar__close">×</span>
                  </div>
                  <div class="mockup-body mockup-body--timeline">
                    <div class="timeline-step">
                      <span class="timeline-badge timeline-badge--1">1</span>
                      <div>
                        <strong>保存文件后，点击软件右上角 ×</strong>
                        <small>推荐方式 · 确保结果写入 UserSpace</small>
                      </div>
                    </div>
                    <div class="timeline-line" />
                    <div class="timeline-step">
                      <span class="timeline-badge timeline-badge--2">2</span>
                      <div>
                        <strong>系统检测退出并注销远端会话</strong>
                        <small>自动释放并发名额，避免残留进程</small>
                      </div>
                    </div>
                    <div class="timeline-line" />
                    <div class="timeline-step timeline-step--done">
                      <span class="timeline-badge timeline-badge--3">✓</span>
                      <div>
                        <strong>浏览器标签页约 6–8 秒自动关闭</strong>
                        <small>告别长期黑屏等待</small>
                      </div>
                    </div>
                    <div class="timeline-caution">
                      直接关闭网页标签 ≠ 退出软件，远端会保留约 60 秒断连会话。
                    </div>
                  </div>
                </div>
              </Transition>
            </div>

            <div class="guide-stage__footer">
              <span>支持键盘 ← / → 切换，Esc 关闭</span>
            </div>
          </aside>

          <!-- Right step content -->
          <section class="guide-content">
            <header class="guide-content__top">
              <div class="guide-content__meta">
                <span class="guide-pill">新手引导</span>
                <span class="guide-step-counter">{{ currentStepIndex + 1 }} / {{ steps.length }}</span>
              </div>
              <button
                type="button"
                class="guide-close-btn"
                aria-label="关闭引导"
                data-testid="onboarding-close-btn"
                @click="handleClose"
              >
                <svg viewBox="0 0 20 20" fill="none">
                  <path d="M5.5 5.5 14.5 14.5M14.5 5.5 5.5 14.5" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/>
                </svg>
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
                  'guide-rail__item--done': idx < currentStepIndex,
                }"
                :data-testid="`onboarding-step-tab-${idx}`"
                @click="goToStep(idx)"
              >
                <span class="guide-rail__bar" />
                <span class="guide-rail__label">{{ step.shortLabel }}</span>
              </button>
            </nav>

            <div class="guide-body">
              <Transition name="guide-slide" mode="out-in">
                <div :key="activeStep.key" class="guide-step-panel">
                  <h2 id="portal-guide-title" class="guide-title">{{ activeStep.title }}</h2>
                  <p class="guide-lead">{{ activeStep.lead }}</p>

                  <ul class="guide-tips">
                    <li v-for="tip in activeStep.tips" :key="tip.title" class="guide-tip">
                      <span class="guide-tip__icon" :class="`guide-tip__icon--${tip.tone || 'neutral'}`" aria-hidden="true">
                        <svg v-if="tip.icon === 'upload'" viewBox="0 0 20 20" fill="none">
                          <path d="M10 13V4m0 0L6.5 7.5M10 4l3.5 3.5M4 13.5v1A1.5 1.5 0 0 0 5.5 16h9a1.5 1.5 0 0 0 1.5-1.5v-1" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/>
                        </svg>
                        <svg v-else-if="tip.icon === 'folder'" viewBox="0 0 20 20" fill="none">
                          <path d="M3 6a1.5 1.5 0 0 1 1.5-1.5h3.8l1.5 1.8H15.5A1.5 1.5 0 0 1 17 7.8v6.7a1.5 1.5 0 0 1-1.5 1.5h-11A1.5 1.5 0 0 1 3 14.5V6Z" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"/>
                        </svg>
                        <svg v-else-if="tip.icon === 'shield'" viewBox="0 0 20 20" fill="none">
                          <path d="M10 2.5 16 5v4.5c0 3.7-2.5 6.8-6 8-3.5-1.2-6-4.3-6-8V5l6-2.5Z" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"/>
                          <path d="m7.5 10.2 1.7 1.7 3.4-3.6" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/>
                        </svg>
                        <svg v-else-if="tip.icon === 'layers'" viewBox="0 0 20 20" fill="none">
                          <path d="M10 3 17 6.8 10 10.6 3 6.8 10 3ZM3 10.5l7 3.7 7-3.7M3 13.7l7 3.6 7-3.6" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round" stroke-linecap="round"/>
                        </svg>
                        <svg v-else-if="tip.icon === 'maximize'" viewBox="0 0 20 20" fill="none">
                          <path d="M4 8V4h4M16 8V4h-4M4 12v4h4M16 12v4h-4" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/>
                        </svg>
                        <svg v-else-if="tip.icon === 'spark'" viewBox="0 0 20 20" fill="none">
                          <path d="m10 2.8 1.8 4.4 4.4 1.8-4.4 1.8-1.8 4.4-1.8-4.4-4.4-1.8 4.4-1.8 1.8-4.4Z" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"/>
                        </svg>
                        <svg v-else-if="tip.icon === 'drive'" viewBox="0 0 20 20" fill="none">
                          <rect x="2.5" y="6.5" width="15" height="7" rx="2" stroke="currentColor" stroke-width="1.6"/>
                          <path d="M6 10h4" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/>
                          <circle cx="14" cy="10" r="1.2" fill="currentColor"/>
                        </svg>
                        <svg v-else-if="tip.icon === 'warning'" viewBox="0 0 20 20" fill="none">
                          <path d="M10 3.2 17 15.8H3L10 3.2Z" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"/>
                          <path d="M10 8v3.6M10 13.9h.01" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/>
                        </svg>
                        <svg v-else-if="tip.icon === 'copy'" viewBox="0 0 20 20" fill="none">
                          <rect x="7" y="7" width="9.5" height="9.5" rx="1.8" stroke="currentColor" stroke-width="1.6"/>
                          <path d="M5 13H4.5A1.5 1.5 0 0 1 3 11.5v-7A1.5 1.5 0 0 1 4.5 3h7A1.5 1.5 0 0 1 13 4.5V5" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/>
                        </svg>
                        <svg v-else-if="tip.icon === 'power'" viewBox="0 0 20 20" fill="none">
                          <path d="M10 3.5v6M6.2 5.6a5.8 5.8 0 1 0 7.6 0" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/>
                        </svg>
                        <svg v-else-if="tip.icon === 'clock'" viewBox="0 0 20 20" fill="none">
                          <circle cx="10" cy="10" r="7" stroke="currentColor" stroke-width="1.6"/>
                          <path d="M10 6v4.2l2.8 1.8" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/>
                        </svg>
                        <svg v-else viewBox="0 0 20 20" fill="none">
                          <rect x="3" y="4.5" width="14" height="11" rx="2" stroke="currentColor" stroke-width="1.6"/>
                          <path d="M3 8.5h14" stroke="currentColor" stroke-width="1.6"/>
                        </svg>
                      </span>
                      <div class="guide-tip__copy">
                        <strong>{{ tip.title }}</strong>
                        <p>{{ tip.description }}</p>
                      </div>
                    </li>
                  </ul>

                  <!-- Special copy bar on Step 3 -->
                  <div v-if="activeStep.key === 'find-drive'" class="guide-copy-box">
                    <div class="guide-copy-box__info">
                      <span class="guide-copy-box__label">快速复制共享路径</span>
                      <code>{{ REMOTE_USER_SPACE_UNC }}</code>
                    </div>
                    <button
                      type="button"
                      class="guide-copy-btn"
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
                    {{ activeStep.ctaLabel }}
                    <span aria-hidden="true">→</span>
                  </button>
                </div>
              </Transition>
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
                  class="guide-btn guide-btn--ghost"
                  data-testid="onboarding-prev-btn"
                  @click="prevStep"
                >
                  上一步
                </button>
                <button
                  type="button"
                  class="guide-btn guide-btn--primary"
                  data-testid="onboarding-next-btn"
                  @click="handlePrimaryAction"
                >
                  {{ isLastStep ? '完成并开始使用' : '下一步' }}
                  <span v-if="!isLastStep" aria-hidden="true">→</span>
                </button>
              </div>
            </footer>
          </section>
        </div>
      </div>
    </Transition>
  </Teleport>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'

import {
  copyRemoteUserSpaceUnc,
  REMOTE_USER_SPACE_DISPLAY,
  REMOTE_USER_SPACE_UNC,
  useOnboardingGuide,
} from '@/shell/useOnboardingGuide'

const router = useRouter()
const {
  isOpen,
  currentStepIndex,
  steps,
  closeGuide,
  goToStep,
  nextStep,
  prevStep,
  setSeen,
} = useOnboardingGuide()

const dontAutoOpen = ref(true)
const copied = ref(false)
let copyResetTimer: ReturnType<typeof setTimeout> | null = null

const activeStep = computed(() => steps[currentStepIndex.value] ?? steps[0])
const isLastStep = computed(() => currentStepIndex.value === steps.length - 1)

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
    if (copyResetTimer) {
      clearTimeout(copyResetTimer)
    }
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
  if (copyResetTimer) {
    clearTimeout(copyResetTimer)
  }
})
</script>

<style scoped>
.guide-overlay {
  position: fixed;
  inset: 0;
  z-index: 1200;
  display: grid;
  place-items: center;
  padding: 24px;
  background: rgba(10, 11, 13, 0.56);
  backdrop-filter: blur(8px);
}

.guide-dialog {
  width: min(1060px, 100%);
  height: min(690px, calc(100vh - 40px));
  display: grid;
  grid-template-columns: minmax(0, 1.02fr) minmax(0, 1.08fr);
  overflow: hidden;
  border-radius: 28px;
  background: var(--portal-color-surface, #ffffff);
  box-shadow: 0 32px 84px rgba(7, 12, 24, 0.34), 0 0 0 1px rgba(255, 255, 255, 0.14);
}

/* Left obsidian visual stage */
.guide-stage {
  position: relative;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  padding: 26px 28px;
  overflow: hidden;
  background: linear-gradient(155deg, #0b101b 0%, #0a0b0d 55%, #0e172a 100%);
  color: #f8fafc;
}

.guide-stage__glow {
  position: absolute;
  border-radius: 999px;
  filter: blur(52px);
  pointer-events: none;
}

.guide-stage__glow--top {
  top: -80px;
  right: -40px;
  width: 260px;
  height: 260px;
  background: rgba(0, 82, 255, 0.38);
}

.guide-stage__glow--bottom {
  bottom: -90px;
  left: -50px;
  width: 240px;
  height: 240px;
  background: rgba(5, 177, 105, 0.18);
}

.guide-stage__grid {
  position: absolute;
  inset: 0;
  background-image: radial-gradient(rgba(255, 255, 255, 0.09) 1px, transparent 1px);
  background-size: 20px 20px;
  mask-image: linear-gradient(to bottom, rgba(0, 0, 0, 0.7), rgba(0, 0, 0, 0.15));
  pointer-events: none;
}

.guide-stage__top,
.guide-stage__canvas,
.guide-stage__footer {
  position: relative;
  z-index: 1;
}

.guide-stage__top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.guide-stage__badge {
  padding: 5px 11px;
  border-radius: 999px;
  border: 1px solid rgba(122, 166, 255, 0.35);
  background: rgba(0, 82, 255, 0.22);
  color: #9ec0ff;
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.08em;
}

.guide-stage__brand {
  color: rgba(226, 232, 240, 0.68);
  font-size: 12px;
  letter-spacing: 0.03em;
}

.guide-stage__canvas {
  display: grid;
  align-items: center;
  min-height: 390px;
  padding: 20px 0;
}

.guide-stage__footer {
  color: rgba(148, 163, 184, 0.8);
  font-size: 12px;
}

/* Mockup shells */
.mockup-card {
  overflow: hidden;
  border-radius: 18px;
  border: 1px solid rgba(255, 255, 255, 0.14);
  background: rgba(17, 24, 39, 0.86);
  box-shadow: 0 24px 48px rgba(0, 0, 0, 0.38);
  backdrop-filter: blur(12px);
}

.mockup-winbar {
  display: flex;
  align-items: center;
  gap: 7px;
  padding: 11px 14px;
  border-bottom: 1px solid rgba(255, 255, 255, 0.08);
  background: rgba(255, 255, 255, 0.04);
  font-size: 12px;
  color: #cbd5e1;
}

.dot {
  width: 9px;
  height: 9px;
  border-radius: 999px;
}

.dot--red { background: #ff5f57; }
.dot--amber { background: #febc2e; }
.dot--green { background: #28c840; }

.mockup-winbar__title {
  margin-left: 6px;
  flex: 1;
  color: #e2e8f0;
  font-weight: 500;
}

.mockup-quota {
  padding: 2px 8px;
  border-radius: 999px;
  background: rgba(0, 82, 255, 0.28);
  color: #a7c5ff;
  font-size: 11px;
  font-weight: 600;
}

.mockup-winbar__close {
  display: grid;
  place-items: center;
  width: 24px;
  height: 24px;
  border-radius: 6px;
  background: rgba(239, 68, 68, 0.22);
  color: #fca5a5;
  font-weight: 700;
}

.mockup-body {
  padding: 16px;
  display: grid;
  gap: 10px;
}

/* Step 1 files */
.mockup-file-row {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 12px;
  border-radius: 12px;
  border: 1px solid rgba(255, 255, 255, 0.06);
  background: rgba(255, 255, 255, 0.04);
}

.file-icon {
  display: grid;
  place-items: center;
  width: 28px;
  height: 28px;
  border-radius: 8px;
  background: rgba(56, 189, 248, 0.16);
  color: #60a5fa;
}

.file-icon--out {
  background: rgba(5, 177, 105, 0.18);
  color: #34d399;
}

.file-icon svg {
  width: 16px;
  height: 16px;
}

.mockup-file-name {
  flex: 1;
  color: #f1f5f9;
  font-size: 13px;
  font-weight: 600;
}

.mockup-file-meta {
  color: #94a3b8;
  font-size: 11px;
}

.mockup-upload-float {
  margin-top: 6px;
  padding: 13px 14px;
  border-radius: 14px;
  border: 1px solid rgba(96, 165, 250, 0.36);
  background: linear-gradient(135deg, rgba(0, 82, 255, 0.24), rgba(15, 23, 42, 0.92));
  display: grid;
  gap: 8px;
}

.mockup-upload-float__top,
.mockup-upload-float__meta {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 12px;
}

.mockup-upload-float__top strong,
.mockup-upload-float__top span:first-child {
  color: #fff;
  font-weight: 600;
}

.mockup-upload-float__ok {
  color: #4ade80;
  font-weight: 600;
  font-size: 11px;
}

.mockup-upload-float__meta {
  color: #bfdbfe;
  font-size: 11px;
}

.mockup-progress {
  height: 6px;
  overflow: hidden;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.12);
}

.mockup-progress__fill {
  width: 100%;
  height: 100%;
  border-radius: inherit;
  background: linear-gradient(90deg, #0052ff, #38bdf8, #34d399);
}

/* Step 2 apps */
.mockup-tabs {
  display: flex;
  gap: 6px;
  padding: 10px 12px 0;
  border-bottom: 1px solid rgba(255, 255, 255, 0.08);
  background: rgba(255, 255, 255, 0.03);
}

.mockup-tab {
  padding: 8px 12px;
  border-radius: 10px 10px 0 0;
  color: #94a3b8;
  font-size: 11px;
  font-weight: 500;
}

.mockup-tab--active {
  background: rgba(0, 82, 255, 0.28);
  color: #fff;
  border: 1px solid rgba(96, 165, 250, 0.3);
  border-bottom: none;
}

.mockup-app-card {
  padding: 13px 14px;
  border-radius: 14px;
  border: 1px solid rgba(255, 255, 255, 0.09);
  background: rgba(255, 255, 255, 0.05);
  display: grid;
  gap: 10px;
}

.mockup-app-card--primary {
  border-color: rgba(96, 165, 250, 0.42);
  background: rgba(0, 82, 255, 0.16);
}

.mockup-app-card__head {
  display: flex;
  align-items: center;
  gap: 10px;
}

.mockup-app-card__head strong {
  display: block;
  color: #fff;
  font-size: 13px;
}

.mockup-app-card__head small {
  color: #94a3b8;
  font-size: 11px;
}

.app-glyph {
  display: grid;
  place-items: center;
  width: 34px;
  height: 34px;
  border-radius: 10px;
  font-weight: 800;
  font-size: 15px;
  color: #fff;
}

.app-glyph--cad { background: linear-gradient(135deg, #ef4444, #b91c1c); }
.app-glyph--cfd { background: linear-gradient(135deg, #f59e0b, #d97706); }

.pill-ok {
  margin-left: auto;
  padding: 3px 9px;
  border-radius: 999px;
  background: rgba(5, 177, 105, 0.22);
  color: #4ade80;
  font-size: 11px;
  font-weight: 600;
}

.mockup-app-card__meta {
  display: flex;
  gap: 8px;
}

.mockup-app-card__meta span {
  padding: 3px 8px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.08);
  color: #cbd5e1;
  font-size: 11px;
}

.mockup-flow-pill {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px 12px;
  border-radius: 12px;
  background: rgba(5, 177, 105, 0.14);
  border: 1px solid rgba(52, 211, 153, 0.28);
  color: #a7f3d0;
  font-size: 12px;
}

.pulse-dot {
  width: 8px;
  height: 8px;
  border-radius: 999px;
  background: #34d399;
  box-shadow: 0 0 0 4px rgba(52, 211, 153, 0.24);
}

/* Step 3: High-clarity Windows Explorer mockup */
.mockup-card--explorer {
  background: #f8fafc;
  color: #0f172a;
  border-color: rgba(255, 255, 255, 0.5);
}

.explorer-titlebar {
  display: flex;
  align-items: center;
  gap: 7px;
  padding: 9px 13px;
  background: #ffffff;
  border-bottom: 1px solid #e2e8f0;
  font-size: 12px;
  font-weight: 600;
  color: #0f172a;
}

.explorer-ico {
  width: 15px;
  height: 15px;
  color: #0052ff;
}

.explorer-win-btns {
  margin-left: auto;
  letter-spacing: 0.25em;
  color: #64748b;
  font-size: 11px;
  font-weight: 400;
}

.explorer-addr {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 10px 12px 0;
  padding: 6px 10px;
  border-radius: 8px;
  border: 1px solid #dbe2ea;
  background: #ffffff;
  font-size: 11px;
}

.explorer-addr__crumb {
  color: #0f172a;
  font-weight: 600;
}

.explorer-addr__sep {
  color: #94a3b8;
}

.explorer-addr__hint {
  color: #0052ff;
  font-weight: 600;
}

.explorer-layout {
  display: grid;
  grid-template-columns: 74px minmax(0, 1fr);
  gap: 10px;
  padding: 12px;
}

.explorer-nav {
  display: grid;
  gap: 4px;
  align-content: start;
  padding-right: 8px;
  border-right: 1px solid #e2e8f0;
}

.explorer-nav__item {
  padding: 6px 8px;
  border-radius: 7px;
  color: #64748b;
  font-size: 11px;
}

.explorer-nav__item--active {
  background: #e8f0ff;
  color: #0052ff;
  font-weight: 700;
}

.explorer-content {
  display: grid;
  gap: 8px;
}

.explorer-group-label {
  font-size: 11px;
  font-weight: 600;
  color: #64748b;
}

.explorer-group-label--accent {
  margin-top: 4px;
  color: #0052ff;
}

.explorer-drive-muted {
  display: flex;
  align-items: center;
  gap: 6px;
  opacity: 0.65;
}

.drive-mini {
  padding: 3px 8px;
  border-radius: 6px;
  background: #e2e8f0;
  color: #334155;
  font-size: 11px;
  font-weight: 700;
}

.explorer-drive-note {
  margin-left: 2px;
  color: #64748b;
  font-size: 10px;
}

.explorer-target-drive {
  position: relative;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 12px;
  border-radius: 12px;
  border: 2px solid #0052ff;
  background: linear-gradient(135deg, #eff6ff 0%, #ffffff 100%);
  box-shadow: 0 0 0 4px rgba(0, 82, 255, 0.16), 0 10px 24px rgba(0, 82, 255, 0.18);
  animation: target-pulse 2.2s ease-in-out infinite;
}

@keyframes target-pulse {
  0%, 100% {
    box-shadow: 0 0 0 4px rgba(0, 82, 255, 0.14), 0 10px 24px rgba(0, 82, 255, 0.16);
  }
  50% {
    box-shadow: 0 0 0 7px rgba(0, 82, 255, 0.24), 0 12px 28px rgba(0, 82, 255, 0.24);
  }
}

.explorer-target-pointer {
  position: absolute;
  top: -11px;
  right: 10px;
  padding: 2px 8px;
  border-radius: 999px;
  background: #0052ff;
  color: #fff;
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.04em;
}

.drive-icon-rdp {
  flex: none;
  width: 34px;
  height: 30px;
}

.explorer-target-text strong {
  display: block;
  color: #0a0b0d;
  font-size: 13px;
  font-weight: 700;
}

.explorer-target-text span {
  display: block;
  margin-top: 2px;
  color: #0052ff;
  font-size: 11px;
  font-weight: 500;
}

.explorer-unc-chip {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 9px 13px;
  border-top: 1px solid #e2e8f0;
  background: #0f172a;
  color: #e2e8f0;
  font-size: 11px;
}

.explorer-unc-chip__k {
  color: #7aa6ff;
  font-weight: 700;
}

.explorer-unc-chip code {
  color: #ffffff;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 12px;
}

/* Step 4 timeline */
.mockup-body--timeline {
  gap: 0;
  padding: 18px 16px;
}

.timeline-step {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 10px 12px;
  border-radius: 12px;
  border: 1px solid rgba(255, 255, 255, 0.08);
  background: rgba(255, 255, 255, 0.04);
}

.timeline-step--done {
  border-color: rgba(52, 211, 153, 0.35);
  background: rgba(5, 177, 105, 0.14);
}

.timeline-step strong {
  display: block;
  color: #f8fafc;
  font-size: 13px;
}

.timeline-step small {
  color: #94a3b8;
  font-size: 11px;
}

.timeline-step--done small {
  color: #a7f3d0;
}

.timeline-badge {
  flex: none;
  display: grid;
  place-items: center;
  width: 28px;
  height: 28px;
  border-radius: 999px;
  font-size: 13px;
  font-weight: 700;
}

.timeline-badge--1 { background: rgba(239, 68, 68, 0.25); color: #fca5a5; }
.timeline-badge--2 { background: rgba(0, 82, 255, 0.3); color: #93c5fd; }
.timeline-badge--3 { background: #05b169; color: #fff; }

.timeline-line {
  width: 2px;
  height: 14px;
  margin-left: 25px;
  background: rgba(255, 255, 255, 0.14);
}

.timeline-caution {
  margin-top: 14px;
  padding: 10px 12px;
  border-radius: 11px;
  border: 1px solid rgba(245, 158, 11, 0.35);
  background: rgba(245, 158, 11, 0.12);
  color: #fde68a;
  font-size: 11px;
  line-height: 1.5;
}

/* Right content pane */
.guide-content {
  display: flex;
  flex-direction: column;
  height: 100%;
  padding: 22px 30px 20px;
  min-width: 0;
  min-height: 0;
  overflow: hidden;
}

.guide-content__top {
  flex: none;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.guide-content__meta {
  display: flex;
  align-items: center;
  gap: 10px;
}

.guide-pill {
  padding: 4px 10px;
  border-radius: 999px;
  background: rgba(0, 82, 255, 0.09);
  color: var(--portal-color-primary, #0052ff);
  font-size: 12px;
  font-weight: 700;
}

.guide-step-counter {
  color: var(--portal-color-muted, #7c828a);
  font-size: 13px;
  font-weight: 600;
}

.guide-close-btn {
  flex: none;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 34px;
  height: 34px;
  padding: 0;
  border: 1px solid var(--portal-color-border, #dee1e6);
  border-radius: 999px;
  background: var(--portal-color-surface, #fff);
  color: var(--portal-color-body, #5b616e);
  cursor: pointer;
  transition: border-color 0.18s ease, color 0.18s ease, background 0.18s ease;
}

.guide-close-btn:hover {
  border-color: var(--portal-color-ink, #0a0b0d);
  color: var(--portal-color-ink, #0a0b0d);
  background: var(--portal-color-surface-soft, #eef0f3);
}

.guide-close-btn svg {
  width: 16px;
  height: 16px;
}

.guide-rail {
  flex: none;
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 8px;
  margin-top: 14px;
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
  border-radius: 999px;
  background: var(--portal-color-surface-soft, #eef0f3);
  transition: background 0.2s ease;
}

.guide-rail__item--done .guide-rail__bar {
  background: rgba(0, 82, 255, 0.42);
}

.guide-rail__item--active .guide-rail__bar {
  background: var(--portal-color-primary, #0052ff);
}

.guide-rail__label {
  font-size: 12px;
  color: var(--portal-color-muted, #7c828a);
  font-weight: 500;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.guide-rail__item--active .guide-rail__label {
  color: var(--portal-color-primary, #0052ff);
  font-weight: 700;
}

.guide-body {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 18px 2px 12px 0;
}

.guide-step-panel {
  display: grid;
  gap: 12px;
}

.guide-title {
  margin: 0;
  font-size: 22px;
  line-height: 1.28;
  letter-spacing: -0.02em;
  color: var(--portal-color-ink, #0a0b0d);
}

.guide-lead {
  margin: 0;
  color: var(--portal-color-body, #5b616e);
  font-size: 13.5px;
  line-height: 1.58;
}

.guide-tips {
  list-style: none;
  margin: 2px 0 0;
  padding: 0;
  display: grid;
  gap: 9px;
}

.guide-tip {
  display: flex;
  align-items: flex-start;
  gap: 11px;
  padding: 10px 12px;
  border-radius: 14px;
  border: 1px solid #eceff4;
  background: #fafbfc;
}

.guide-tip__icon {
  flex: none;
  display: grid;
  place-items: center;
  width: 32px;
  height: 32px;
  border-radius: 10px;
}

.guide-tip__icon svg {
  width: 17px;
  height: 17px;
}

.guide-tip__icon--primary {
  background: rgba(0, 82, 255, 0.1);
  color: var(--portal-color-primary, #0052ff);
}

.guide-tip__icon--success {
  background: rgba(5, 177, 105, 0.12);
  color: var(--portal-color-success, #05b169);
}

.guide-tip__icon--warning {
  background: rgba(244, 176, 0, 0.16);
  color: #9a6700;
}

.guide-tip__icon--neutral {
  background: #e9edf3;
  color: #334155;
}

.guide-tip__copy strong {
  display: block;
  font-size: 14px;
  color: var(--portal-color-ink, #0a0b0d);
}

.guide-tip__copy p {
  margin: 3px 0 0;
  font-size: 13px;
  line-height: 1.55;
  color: var(--portal-color-body, #5b616e);
}

.guide-copy-box {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 9px 13px;
  border-radius: 13px;
  border: 1px solid rgba(0, 82, 255, 0.22);
  background: rgba(0, 82, 255, 0.05);
}

.guide-copy-box__info {
  display: grid;
  gap: 2px;
}

.guide-copy-box__label {
  font-size: 11px;
  color: var(--portal-color-primary, #0052ff);
  font-weight: 600;
}

.guide-copy-box code {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 13px;
  font-weight: 700;
  color: var(--portal-color-ink, #0a0b0d);
}

.guide-copy-btn {
  flex: none;
  padding: 7px 14px;
  border: none;
  border-radius: 999px;
  background: var(--portal-color-primary, #0052ff);
  color: #fff;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  transition: background 0.18s ease, transform 0.14s ease;
}

.guide-copy-btn:hover {
  background: var(--portal-color-primary-strong, #003ecc);
}

.guide-copy-btn--copied {
  background: var(--portal-color-success, #05b169);
}

.guide-quick-link {
  width: fit-content;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 0;
  border: none;
  background: transparent;
  color: var(--portal-color-primary, #0052ff);
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
}

.guide-quick-link:hover {
  text-decoration: underline;
}

.guide-footer {
  flex: none;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  padding-top: 14px;
  border-top: 1px solid #eceff4;
}

.guide-checkbox {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  color: var(--portal-color-body, #5b616e);
  font-size: 13px;
  cursor: pointer;
  user-select: none;
}

.guide-checkbox input {
  width: 15px;
  height: 15px;
  accent-color: var(--portal-color-primary, #0052ff);
}

.guide-footer__actions {
  display: flex;
  align-items: center;
  gap: 10px;
}

.guide-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-height: 40px;
  padding: 0 18px;
  border-radius: 999px;
  font-size: 14px;
  font-weight: 600;
  cursor: pointer;
  transition: background 0.18s ease, border-color 0.18s ease, color 0.18s ease, transform 0.12s ease;
}

.guide-btn--ghost {
  border: 1px solid var(--portal-color-border, #dee1e6);
  background: var(--portal-color-surface, #fff);
  color: var(--portal-color-ink, #0a0b0d);
}

.guide-btn--ghost:hover {
  border-color: var(--portal-color-ink, #0a0b0d);
}

.guide-btn--primary {
  border: none;
  background: var(--portal-color-primary, #0052ff);
  color: #fff;
  box-shadow: 0 8px 20px rgba(0, 82, 255, 0.24);
}

.guide-btn--primary:hover {
  background: var(--portal-color-primary-strong, #003ecc);
}

/* Transitions */
.guide-backdrop-enter-active,
.guide-backdrop-leave-active {
  transition: opacity 0.22s ease;
}

.guide-backdrop-enter-from,
.guide-backdrop-leave-to {
  opacity: 0;
}

.guide-slide-enter-active,
.guide-slide-leave-active,
.stage-swap-enter-active,
.stage-swap-leave-active {
  transition: opacity 0.2s ease, transform 0.2s ease;
}

.guide-slide-enter-from {
  opacity: 0;
  transform: translateX(12px);
}

.guide-slide-leave-to {
  opacity: 0;
  transform: translateX(-12px);
}

.stage-swap-enter-from {
  opacity: 0;
  transform: translateY(10px) scale(0.98);
}

.stage-swap-leave-to {
  opacity: 0;
  transform: translateY(-10px) scale(0.98);
}

@media (max-width: 880px) {
  .guide-dialog {
    grid-template-columns: 1fr;
    max-height: calc(100vh - 28px);
    overflow-y: auto;
  }

  .guide-stage__canvas {
    min-height: 240px;
    padding: 16px 0;
  }

  .guide-stage__footer {
    display: none;
  }
}
</style>
