<template>
  <section class="workspace-view">
    <header class="workspace-view__header">
      <div>
        <h1>用户空间</h1>
        <p>浏览、上传、下载、移动和整理你的远程应用文件。</p>
      </div>
      <div v-if="workspace.quota" class="workspace-view__quota">
        <strong>{{ workspace.quota.used_display }}</strong>
        <span>/ {{ workspace.quota.quota_display }}</span>
        <span>{{ workspace.quota.usage_percent }}%</span>
      </div>
    </header>

    <div class="workspace-view__path">
      <div class="workspace-view__path-main">
        当前路径：<code>{{ workspace.currentPath || '根目录' }}</code>
      </div>
      <div class="workspace-view__remote-tip">
        <span>远程软件内位置：<strong>此电脑 › {{ REMOTE_USER_SPACE_DISPLAY }}</strong>（自绘软件选 <code>U:</code>）</span>
        <button
          type="button"
          class="workspace-tip-btn"
          :class="{ 'workspace-tip-btn--done': copiedUnc }"
          data-testid="workspace-copy-unc"
          @click="handleCopyUnc"
        >
          {{ copiedUnc ? '已复制' : '复制路径' }}
        </button>
        <button
          type="button"
          class="workspace-tip-link"
          data-testid="workspace-open-guide"
          @click="openGuide(2)"
        >
          查看路径图解
        </button>
      </div>
    </div>

    <section
      v-if="workspace.uploadTasks.length > 0"
      class="workspace-upload-panel"
      aria-live="polite"
      data-testid="workspace-upload-panel"
    >
      <div class="workspace-upload-panel__header">
        <strong>上传队列</strong>
        <span>{{ uploadSummary }}</span>
      </div>
      <article
        v-for="task in workspace.uploadTasks"
        :key="task.id"
        class="workspace-upload-card"
        :class="`workspace-upload-card--${task.status}`"
        :data-testid="`upload-task-${task.name}`"
      >
        <div class="workspace-upload-card__topline">
          <strong>{{ task.name }}</strong>
          <span>{{ formatUploadStatus(task) }}</span>
        </div>
        <div class="workspace-upload-card__bar" :aria-label="`${task.name} 上传进度 ${uploadPercent(task)}%`">
          <div class="workspace-upload-card__fill" :style="{ width: `${uploadPercent(task)}%` }"></div>
        </div>
        <div class="workspace-upload-card__meta">
          <span>{{ formatUploadBytes(task) }}</span>
          <span>{{ formatUploadSpeed(task) }}</span>
        </div>
      </article>
    </section>

    <FileBrowser
      :current-path="workspace.currentPath"
      :items="workspace.items"
      :loading="workspace.loading"
      :error-message="workspace.errorMessage"
      :directory-loader="workspace.listDirectoryItems"
      @refresh="handleRefresh"
      @navigate="handleNavigate"
      @open-directory="handleOpenDirectory"
      @create-directory="handleCreateDirectory"
      @delete-entry="handleDeleteEntry"
      @download-entry="handleDownloadEntry"
      @view-entry="handleViewEntry"
      @move-entry="handleMoveEntry"
      @upload-files="handleUploadFiles"
    />
  </section>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import FileBrowser from '@/modules/my/components/FileBrowser.vue'
import { useWorkspaceStore } from '@/modules/my/stores/workspace'
import type { MoveEntryPayload, WorkspaceFileItem, WorkspaceUploadTask } from '@/modules/my/types/files'
import {
  copyRemoteUserSpaceUnc,
  REMOTE_USER_SPACE_DISPLAY,
  useOnboardingGuide,
} from '@/shell/useOnboardingGuide'

const route = useRoute()
const router = useRouter()
const workspace = useWorkspaceStore()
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

const uploadSummary = computed(() => {
  const active = workspace.uploadTasks.filter((task) => task.status === 'preparing' || task.status === 'uploading').length
  const done = workspace.uploadTasks.filter((task) => task.status === 'done').length
  const failed = workspace.uploadTasks.filter((task) => task.status === 'error').length
  return `进行中 ${active}，完成 ${done}，失败 ${failed}`
})

function normalizePath(path: string) {
  return path.replace(/\\/g, '/').trim().replace(/^\/+/, '').replace(/\/+$/, '')
}

function queryPath() {
  return typeof route.query.path === 'string' ? normalizePath(route.query.path) : ''
}

function joinPath(base: string, name: string) {
  const cleanedBase = normalizePath(base)
  const cleanedName = normalizePath(name)

  if (!cleanedBase) {
    return cleanedName
  }
  if (!cleanedName) {
    return cleanedBase
  }
  return `${cleanedBase}/${cleanedName}`
}

function uploadPercent(task: WorkspaceUploadTask) {
  if (task.size <= 0) {
    return task.status === 'done' ? 100 : 0
  }
  return Math.min(Math.round((task.uploadedBytes / task.size) * 100), 100)
}

function formatBytes(bytes: number) {
  if (bytes < 1024) {
    return `${bytes} B`
  }
  if (bytes < 1048576) {
    return `${(bytes / 1024).toFixed(1)} KB`
  }
  if (bytes < 1073741824) {
    return `${(bytes / 1048576).toFixed(1)} MB`
  }
  return `${(bytes / 1073741824).toFixed(2)} GB`
}

function formatUploadBytes(task: WorkspaceUploadTask) {
  return `${formatBytes(task.uploadedBytes)} / ${formatBytes(task.size)}`
}

function formatUploadSpeed(task: WorkspaceUploadTask) {
  if (task.status === 'preparing') {
    return '准备中'
  }
  if (task.status === 'done') {
    return '完成'
  }
  if (task.status === 'error') {
    return '失败'
  }
  if (task.speedBytesPerSecond <= 0) {
    return '计算速度中'
  }
  return `${formatBytes(Math.round(task.speedBytesPerSecond))}/s`
}

function formatUploadStatus(task: WorkspaceUploadTask) {
  if (task.status === 'error') {
    return task.message || '上传失败'
  }
  if (task.status === 'done') {
    return '上传完成'
  }
  if (task.status === 'preparing') {
    return '正在准备'
  }
  return `${uploadPercent(task)}%`
}

async function syncRoutePath(path: string) {
  const normalized = normalizePath(path)
  const current = queryPath()

  if (normalized === current) {
    return
  }

  await router.replace({
    path: '/my/workspace',
    query: normalized ? { path: normalized } : {},
  })
}

async function loadPath(path: string) {
  await workspace.loadDirectory(path)
  await syncRoutePath(workspace.currentPath)
}

async function handleRefresh() {
  await workspace.refresh()
}

async function handleNavigate(path: string) {
  await loadPath(path)
}

async function handleOpenDirectory(item: WorkspaceFileItem) {
  if (!item.is_dir) {
    return
  }

  await loadPath(joinPath(workspace.currentPath, item.name))
}

async function handleCreateDirectory(name: string) {
  await workspace.createFolder(name)
}

async function handleDeleteEntry(item: WorkspaceFileItem) {
  await workspace.deleteEntry(item)
}

async function handleDownloadEntry(item: WorkspaceFileItem) {
  await workspace.downloadEntry(item)
}

function handleViewEntry(item: WorkspaceFileItem) {
  if (item.is_dir) {
    return
  }
  const fullPath = joinPath(workspace.currentPath, item.name)
  window.open(`/portal/viewer?path=${encodeURIComponent(fullPath)}`, '_blank', 'noopener')
}

async function handleMoveEntry(payload: MoveEntryPayload) {
  await workspace.moveEntry(payload)
}

async function handleUploadFiles(files: File[]) {
  await workspace.uploadFiles(files)
}

onMounted(async () => {
  await Promise.all([workspace.loadQuota(), workspace.loadDirectory(queryPath())])
})

watch(
  () => route.query.path,
  async () => {
    const nextPath = queryPath()
    if (nextPath !== workspace.currentPath) {
      await workspace.loadDirectory(nextPath)
    }
  },
)
</script>

<style scoped>
.workspace-view {
  display: grid;
  gap: 16px;
  padding: 22px 24px;
  background: var(--portal-surface);
  border: 1px solid var(--portal-border);
  border-radius: var(--portal-radius-lg);
  box-shadow: var(--portal-shadow-xs);
}

.workspace-view__header {
  display: flex;
  justify-content: space-between;
  gap: 16px;
  align-items: flex-start;
}

.workspace-view__quota {
  display: flex;
  gap: 8px;
  align-items: center;
  padding: 8px 14px;
  border-radius: var(--portal-radius-md);
  border: 1px solid var(--portal-primary-border);
  background: var(--portal-primary-soft);
  color: var(--portal-primary);
  font-size: 13px;
  font-variant-numeric: tabular-nums;
}

.workspace-view__path {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px 16px;
  padding: 10px 14px;
  border-radius: var(--portal-radius-md);
  border: 1px solid var(--portal-border);
  background: var(--portal-surface-subtle);
  color: var(--portal-body);
  font-size: 13px;
}

.workspace-view__remote-tip {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  color: var(--portal-ink);
}

.workspace-tip-btn {
  padding: 4px 10px;
  border: 1px solid var(--portal-primary-border);
  border-radius: var(--portal-radius-sm);
  background: var(--portal-surface);
  color: var(--portal-primary);
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
}

.workspace-tip-btn--done {
  border-color: var(--portal-success-border);
  background: var(--portal-success-surface);
  color: var(--portal-success);
}

.workspace-tip-link {
  padding: 0;
  border: none;
  background: transparent;
  color: var(--portal-primary);
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  text-decoration: underline;
  text-underline-offset: 2px;
}

.workspace-upload-panel {
  display: grid;
  gap: 12px;
  padding: 14px;
  border: 1px solid var(--portal-color-border);
  border-radius: 20px;
  background: linear-gradient(135deg, rgba(0, 82, 255, 0.05) 0%, var(--portal-color-page) 100%);
}

.workspace-upload-panel__header,
.workspace-upload-card__topline,
.workspace-upload-card__meta {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  align-items: center;
}

.workspace-upload-panel__header {
  color: var(--portal-color-primary);
}

.workspace-upload-panel__header span,
.workspace-upload-card__meta,
.workspace-upload-card__topline span {
  color: var(--portal-color-body);
  font-size: 13px;
}

.workspace-upload-card {
  display: grid;
  gap: 10px;
  padding: 12px;
  border: 1px solid var(--portal-color-border);
  border-radius: 18px;
  background: rgba(255, 255, 255, 0.9);
  box-shadow: 0 10px 24px rgba(10, 11, 13, 0.06);
}

.workspace-upload-card--done {
  border-color: rgba(5, 177, 105, 0.24);
  background: rgba(5, 177, 105, 0.06);
}

.workspace-upload-card--error {
  border-color: rgba(207, 32, 47, 0.18);
  background: #fff5f7;
}

.workspace-upload-card--error .workspace-upload-card__topline span {
  color: var(--portal-color-danger);
}

.workspace-upload-card__topline strong {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--portal-color-ink);
}

.workspace-upload-card__bar {
  height: 10px;
  overflow: hidden;
  border-radius: 999px;
  background: var(--portal-color-surface-soft);
}

.workspace-upload-card__fill {
  height: 100%;
  min-width: 10px;
  border-radius: inherit;
  background: linear-gradient(90deg, #2563eb, #38bdf8, #2563eb);
  background-size: 220% 100%;
  transition: width 0.24s ease;
  animation: upload-flow 1.1s linear infinite;
}

.workspace-upload-card--done .workspace-upload-card__fill {
  background: #16a34a;
  animation: none;
}

.workspace-upload-card--error .workspace-upload-card__fill {
  background: #dc2626;
  animation: none;
}

@keyframes upload-flow {
  from {
    background-position: 0 0;
  }
  to {
    background-position: 220% 0;
  }
}

h1 {
  margin: 0 0 6px;
  font-size: 24px;
  font-weight: 700;
  color: var(--portal-ink);
}

p {
  margin: 0;
  font-size: 13.5px;
  color: var(--portal-muted);
}

code {
  color: var(--portal-ink);
}
</style>
