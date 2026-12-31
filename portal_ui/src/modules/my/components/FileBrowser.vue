<template>
  <section
    class="file-browser"
    :class="{ 'file-browser--dragging': isDragOver }"
    @dragover.prevent="isDragOver = true"
    @dragleave.self="isDragOver = false"
    @drop.prevent="handleDrop"
  >
    <header class="file-browser__toolbar">
      <nav class="file-browser__breadcrumbs" aria-label="用户空间路径">
        <button type="button" class="file-browser__crumb" data-testid="breadcrumb-root" @click="$emit('navigate', '')">
          根目录
        </button>
        <template v-for="crumb in breadcrumbs" :key="crumb.path">
          <span class="file-browser__sep" aria-hidden="true">/</span>
          <button
            type="button"
            class="file-browser__crumb"
            :data-testid="`breadcrumb-${crumb.name}`"
            @click="$emit('navigate', crumb.path)"
          >
            {{ crumb.name }}
          </button>
        </template>
      </nav>

      <div class="file-browser__actions">
        <button type="button" class="ui-btn" @click="$emit('refresh')">刷新</button>
        <button type="button" class="ui-btn" data-testid="mkdir-button" @click="openMkdirDialog">
          新建文件夹
        </button>
        <label class="ui-btn ui-btn--primary file-browser__upload">
          上传文件
          <input type="file" multiple @change="handleUpload" />
        </label>
      </div>
    </header>

    <div v-if="errorMessage" class="file-browser__error" role="alert">{{ errorMessage }}</div>
    <div v-else-if="loading" class="file-browser__empty">正在加载目录内容...</div>
    <div v-else-if="items.length === 0" class="file-browser__empty">
      当前目录为空，可直接拖拽模型文件到此区域上传，或点击右上角「上传文件」。
    </div>
    <div v-else class="file-browser__table-wrap">
      <table class="file-browser__table ui-tabular">
        <thead>
          <tr>
            <th>名称</th>
            <th>类型</th>
            <th>大小</th>
            <th>修改时间</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="item in items" :key="item.name">
            <td>
              <button
                v-if="item.is_dir"
                type="button"
                :data-testid="`entry-open-${item.name}`"
                class="file-browser__entry"
                @click="$emit('open-directory', item)"
              >
                <span class="file-browser__tag file-browser__tag--dir" aria-hidden="true">DIR</span>
                <span>{{ item.name }}</span>
              </button>
              <span v-else class="file-browser__file-label">
                <span class="file-browser__tag" aria-hidden="true">FILE</span>
                <span>{{ item.name }}</span>
              </span>
            </td>
            <td>{{ item.is_dir ? '文件夹' : '文件' }}</td>
            <td>{{ item.is_dir ? '-' : formatSize(item.size) }}</td>
            <td>{{ formatTime(item.mtime) }}</td>
            <td class="file-browser__row-actions">
              <button
                v-if="!item.is_dir && isViewerFile(item.name)"
                type="button"
                class="ui-btn file-browser__action-btn"
                :data-testid="`view-${item.name}`"
                @click="$emit('view-entry', item)"
              >
                3D 查看
              </button>
              <button
                v-if="!item.is_dir"
                type="button"
                class="ui-btn file-browser__action-btn"
                :data-testid="`download-${item.name}`"
                @click="$emit('download-entry', item)"
              >
                下载
              </button>
              <button
                type="button"
                class="ui-btn file-browser__action-btn"
                :data-testid="`move-${item.name}`"
                @click="handleMove(item)"
              >
                移动
              </button>
              <button
                type="button"
                class="ui-btn ui-btn--danger file-browser__action-btn"
                :data-testid="`delete-${item.name}`"
                @click="openDeleteDialog(item)"
              >
                删除
              </button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <MoveEntryDialog
      :item="movingItem"
      :current-path="currentPath"
      :directory-loader="directoryLoader"
      @close="movingItem = null"
      @move-entry="handleMoveEntry"
    />

    <UiConfirmDialog
      :open="mkdirDialogOpen"
      mode="prompt"
      title="新建文件夹"
      input-label="文件夹名称"
      input-placeholder="例如：Input、Cases 或 Output"
      confirm-text="创建"
      test-id="mkdir-dialog"
      @cancel="mkdirDialogOpen = false"
      @confirm="confirmCreateDirectory"
    />

    <UiConfirmDialog
      :open="Boolean(deletingItem)"
      mode="confirm"
      tone="danger"
      title="确认删除"
      :message="deletingItem ? `确认永久删除「${deletingItem.name}」吗？该操作不可撤销。` : ''"
      confirm-text="删除"
      test-id="delete-confirm-dialog"
      @cancel="deletingItem = null"
      @confirm="confirmDeleteEntry"
    />
  </section>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'

import UiConfirmDialog from '@/components/ui/UiConfirmDialog.vue'
import MoveEntryDialog from '@/modules/my/components/MoveEntryDialog.vue'
import type { MoveEntryPayload, WorkspaceFileItem } from '@/modules/my/types/files'

const props = defineProps<{
  currentPath: string
  items: WorkspaceFileItem[]
  loading: boolean
  errorMessage: string
  directoryLoader: (path: string) => Promise<WorkspaceFileItem[]>
}>()

const emit = defineEmits<{
  refresh: []
  navigate: [path: string]
  'open-directory': [item: WorkspaceFileItem]
  'create-directory': [name: string]
  'delete-entry': [item: WorkspaceFileItem]
  'download-entry': [item: WorkspaceFileItem]
  'view-entry': [item: WorkspaceFileItem]
  'move-entry': [payload: MoveEntryPayload]
  'upload-files': [files: File[]]
}>()

function normalizePath(path: string) {
  return path.replace(/\\/g, '/').trim().replace(/^\/+/, '').replace(/\/+$/, '')
}

const movingItem = ref<WorkspaceFileItem | null>(null)
const mkdirDialogOpen = ref(false)
const deletingItem = ref<WorkspaceFileItem | null>(null)
const isDragOver = ref(false)

const breadcrumbs = computed(() => {
  const parts = normalizePath(props.currentPath).split('/').filter(Boolean)
  return parts.map((name, index) => ({
    name,
    path: parts.slice(0, index + 1).join('/'),
  }))
})

function openMkdirDialog() {
  mkdirDialogOpen.value = true
}

function confirmCreateDirectory(name: string) {
  const normalized = normalizePath(name)
  mkdirDialogOpen.value = false
  if (normalized) {
    emit('create-directory', normalized)
  }
}

function handleMove(item: WorkspaceFileItem) {
  movingItem.value = item
}

function handleMoveEntry(payload: MoveEntryPayload) {
  emit('move-entry', payload)
  movingItem.value = null
}

function openDeleteDialog(item: WorkspaceFileItem) {
  deletingItem.value = item
}

function confirmDeleteEntry() {
  if (deletingItem.value) {
    emit('delete-entry', deletingItem.value)
  }
  deletingItem.value = null
}

function handleUpload(event: Event) {
  const input = event.target as HTMLInputElement
  const files = Array.from(input.files || [])
  if (files.length > 0) {
    emit('upload-files', files)
  }
  input.value = ''
}

function handleDrop(event: DragEvent) {
  isDragOver.value = false
  const files = Array.from(event.dataTransfer?.files || [])
  if (files.length > 0) {
    emit('upload-files', files)
  }
}

function isViewerFile(name: string) {
  return /\.(vtk|vtp|vtu|stl|obj)$/i.test(name)
}

function formatSize(bytes: number) {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1048576) return `${(bytes / 1024).toFixed(1)} KB`
  if (bytes < 1073741824) return `${(bytes / 1048576).toFixed(1)} MB`
  return `${(bytes / 1073741824).toFixed(2)} GB`
}

function formatTime(mtime: number) {
  if (!mtime) return '-'
  const date = new Date(mtime * 1000)
  return Number.isNaN(date.getTime()) ? '-' : date.toLocaleString('zh-CN', { hour12: false })
}
</script>

<style scoped>
.file-browser {
  display: grid;
  gap: 14px;
  border-radius: var(--portal-radius-md);
  transition: outline-color 0.16s ease, background-color 0.16s ease;
}

.file-browser--dragging {
  outline: 2px dashed var(--portal-primary);
  outline-offset: 6px;
  background: var(--portal-primary-soft);
}

.file-browser__toolbar {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
}

.file-browser__breadcrumbs {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px;
}

.file-browser__crumb {
  min-height: 30px;
  padding: 0 8px;
  border: 1px solid transparent;
  border-radius: var(--portal-radius-sm);
  background: transparent;
  color: var(--portal-primary);
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
}

.file-browser__crumb:hover {
  background: var(--portal-primary-soft);
}

.file-browser__sep {
  color: var(--portal-muted);
}

.file-browser__actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.file-browser__upload {
  position: relative;
  overflow: hidden;
}

.file-browser__upload input {
  position: absolute;
  inset: 0;
  opacity: 0;
  cursor: pointer;
}

.file-browser__table-wrap {
  overflow-x: auto;
  border: 1px solid var(--portal-border);
  border-radius: var(--portal-radius-md);
}

.file-browser__table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13.5px;
}

.file-browser__table th,
.file-browser__table td {
  padding: 10px 12px;
  border-bottom: 1px solid var(--portal-border);
  text-align: left;
  vertical-align: middle;
}

.file-browser__table th {
  background: var(--portal-surface-subtle);
  color: var(--portal-muted);
  font-size: 12px;
  font-weight: 700;
}

.file-browser__table tbody tr:last-child td {
  border-bottom: none;
}

.file-browser__table tbody tr:hover td {
  background: var(--portal-surface-subtle);
}

.file-browser__entry {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 0;
  border: none;
  background: transparent;
  color: var(--portal-primary);
  font-weight: 600;
  cursor: pointer;
}

.file-browser__entry:hover {
  text-decoration: underline;
}

.file-browser__file-label {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  color: var(--portal-ink);
}

.file-browser__tag {
  display: inline-block;
  padding: 1px 5px;
  border-radius: 4px;
  border: 1px solid var(--portal-border);
  background: var(--portal-surface-soft);
  color: var(--portal-muted);
  font-family: var(--portal-font-mono);
  font-size: 10px;
  font-weight: 700;
}

.file-browser__tag--dir {
  border-color: var(--portal-primary-border);
  background: var(--portal-primary-soft);
  color: var(--portal-primary);
}

.file-browser__row-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.file-browser__action-btn {
  min-height: 28px;
  padding: 0 10px;
  font-size: 12px;
}

.file-browser__empty,
.file-browser__error {
  padding: 24px;
  border-radius: var(--portal-radius-md);
  border: 1px dashed var(--portal-border-strong);
  background: var(--portal-surface-subtle);
  color: var(--portal-body);
  text-align: center;
  font-size: 13.5px;
}

.file-browser__error {
  border-style: solid;
  border-color: var(--portal-danger-border);
  background: var(--portal-danger-surface);
  color: var(--portal-danger);
}
</style>
