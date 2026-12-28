<template>
  <section class="commercial-view">
    <header class="commercial-view__header">
      <div>
        <h1>可用软件列表</h1>
        <p>展示当前账号可访问的商业软件资源池。</p>
      </div>
    </header>

    <section class="workflow-ribbon" aria-label="快速上手流程">
      <div class="workflow-ribbon__steps">
        <button type="button" class="workflow-chip" @click="openGuide(0)">
          <span class="workflow-chip__num">1</span>
          <span>上传至「用户空间」</span>
        </button>
        <span class="workflow-ribbon__arrow" aria-hidden="true">→</span>
        <button type="button" class="workflow-chip" @click="openGuide(1)">
          <span class="workflow-chip__num">2</span>
          <span>点击卡片启动软件</span>
        </button>
        <span class="workflow-ribbon__arrow" aria-hidden="true">→</span>
        <button type="button" class="workflow-chip workflow-chip--accent" @click="openGuide(2)">
          <span class="workflow-chip__num">3</span>
          <span>打开 <strong>{{ REMOTE_USER_SPACE_DISPLAY }}</strong></span>
        </button>
      </div>
      <div class="workflow-ribbon__actions">
        <button
          type="button"
          class="workflow-copy"
          :class="{ 'workflow-copy--done': copiedUnc }"
          data-testid="commercial-copy-unc"
          @click="handleCopyUnc"
        >
          {{ copiedUnc ? '已复制路径' : '复制 \\\\tsclient\\UserSpace' }}
        </button>
        <button
          type="button"
          class="workflow-guide-btn"
          data-testid="commercial-open-guide"
          @click="openGuide(0)"
        >
          图文引导
        </button>
      </div>
    </section>

    <AppFilterBar v-model="computeStore.query" />

    <div v-if="computeStore.errorMessage" class="commercial-view__error">
      {{ computeStore.errorMessage }}
    </div>
    <div v-else-if="computeStore.loading" class="commercial-view__empty">加载中...</div>
    <div v-else-if="commercialApps.length === 0" class="commercial-view__empty">暂无可用软件</div>
    <div v-else class="commercial-view__grid">
      <AppCard v-for="app in commercialApps" :key="app.capacity_pool_id ?? app.pool_id ?? app.runtime_id ?? app.id" :app="app" />
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, ref } from 'vue'

import AppCard from '@/modules/compute/components/AppCard.vue'
import AppFilterBar from '@/modules/compute/components/AppFilterBar.vue'
import { useComputeAutoRefresh } from '@/modules/compute/composables/useComputeAutoRefresh'
import {
  copyRemoteUserSpaceUnc,
  REMOTE_USER_SPACE_DISPLAY,
  useOnboardingGuide,
} from '@/shell/useOnboardingGuide'
import { useComputeStore } from '@/stores/compute'

const computeStore = useComputeStore()
const { openGuide } = useOnboardingGuide()
const copiedUnc = ref(false)
let copyTimer: ReturnType<typeof setTimeout> | null = null

async function handleCopyUnc() {
  const ok = await copyRemoteUserSpaceUnc()
  if (ok) {
    copiedUnc.value = true
    if (copyTimer) clearTimeout(copyTimer)
    copyTimer = setTimeout(() => {
      copiedUnc.value = false
    }, 1800)
  }
}

onBeforeUnmount(() => {
  if (copyTimer) clearTimeout(copyTimer)
})

const commercialApps = computed(() =>
  computeStore.filteredApps.filter((app) => !app.app_kind || app.app_kind === 'commercial_software'),
)
useComputeAutoRefresh(computeStore)
</script>

<style scoped>
.commercial-view {
  padding: 24px;
  background: var(--portal-color-surface);
  border: 1px solid var(--portal-color-border);
  border-radius: 24px;
  box-shadow: var(--portal-shadow-soft);
}

.commercial-view__header {
  margin-bottom: 16px;
}

.workflow-ribbon {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 18px;
  padding: 12px 14px;
  border-radius: 18px;
  border: 1px solid rgba(0, 82, 255, 0.14);
  background: linear-gradient(120deg, rgba(0, 82, 255, 0.05) 0%, #f8faff 55%, rgba(5, 177, 105, 0.05) 100%);
}

.workflow-ribbon__steps {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.workflow-chip {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  padding: 6px 11px;
  border: 1px solid rgba(15, 23, 42, 0.08);
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.92);
  color: var(--portal-color-ink);
  font-size: 13px;
  cursor: pointer;
  transition: border-color 0.18s ease, box-shadow 0.18s ease, color 0.18s ease;
}

.workflow-chip:hover {
  border-color: rgba(0, 82, 255, 0.34);
  box-shadow: 0 4px 12px rgba(0, 82, 255, 0.08);
}

.workflow-chip--accent {
  border-color: rgba(0, 82, 255, 0.28);
  background: #eff5ff;
  color: #0b3bb8;
}

.workflow-chip__num {
  display: grid;
  place-items: center;
  width: 19px;
  height: 19px;
  border-radius: 999px;
  background: rgba(0, 82, 255, 0.12);
  color: var(--portal-color-primary);
  font-size: 11px;
  font-weight: 700;
}

.workflow-chip--accent .workflow-chip__num {
  background: var(--portal-color-primary);
  color: #fff;
}

.workflow-ribbon__arrow {
  color: var(--portal-color-muted);
  font-size: 12px;
}

.workflow-ribbon__actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.workflow-copy,
.workflow-guide-btn {
  min-height: 32px;
  padding: 0 12px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  transition: background 0.18s ease, border-color 0.18s ease, color 0.18s ease;
}

.workflow-copy {
  border: 1px solid var(--portal-color-border);
  background: #fff;
  color: var(--portal-color-body);
}

.workflow-copy:hover {
  border-color: var(--portal-color-primary);
  color: var(--portal-color-primary);
}

.workflow-copy--done {
  border-color: rgba(5, 177, 105, 0.4);
  background: rgba(5, 177, 105, 0.1);
  color: #047857;
}

.workflow-guide-btn {
  border: none;
  background: var(--portal-color-primary);
  color: #fff;
}

.workflow-guide-btn:hover {
  background: var(--portal-color-primary-strong);
}

.commercial-view__grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(280px, 1fr));
  gap: 18px;
}

.commercial-view__empty,
.commercial-view__error {
  padding: 32px;
  border-radius: 18px;
  background: var(--portal-color-surface-soft);
  color: var(--portal-color-body);
}

.commercial-view__error {
  color: var(--portal-color-danger);
  background: #fff5f7;
}

h1 {
  margin: 0 0 12px;
  font-size: 32px;
  color: var(--portal-color-ink);
  letter-spacing: -0.02em;
}

p {
  margin: 0;
  color: var(--portal-color-body);
}
</style>
