<template>
  <section class="sdk-timeline ui-surface" data-testid="platform-sdk-timeline-view">
    <header class="sdk-timeline__header">
      <div>
        <h1>平台 SDK</h1>
        <p>记录每次平台版本迭代的能力演进、接口变更说明与配套客户端下载资产。</p>
      </div>
      <div class="sdk-timeline__meta">
        <UiStatusBadge
          v-if="timeline.current_version"
          :label="`当前运行版本 v${timeline.current_version.replace(/^v/i, '')}`"
          tone="success"
        />
        <button type="button" class="ui-btn" :disabled="loading" @click="loadTimeline">
          {{ loading ? '刷新中...' : '刷新' }}
        </button>
      </div>
    </header>

    <div v-if="errorMessage" class="sdk-timeline__state sdk-timeline__state--error" role="alert">
      {{ errorMessage }}
    </div>
    <div v-else-if="loading" class="sdk-timeline__state">正在加载平台版本时间线...</div>
    <div v-else-if="timeline.items.length === 0" class="sdk-timeline__state">
      暂无平台迭代记录，管理员可在「应用与资源池 → 平台版本与 SDK 发布」中新增版本节点。
    </div>

    <ol v-else class="timeline-list" aria-label="平台版本演进时间线">
      <li
        v-for="item in timeline.items"
        :key="item.id"
        class="timeline-item"
        :class="{ 'timeline-item--current': item.is_current_platform }"
        :data-testid="`platform-version-${item.id}`"
      >
        <div class="timeline-item__rail" aria-hidden="true">
          <span class="timeline-item__dot" />
        </div>
        <article class="timeline-item__card">
          <header class="timeline-item__head">
            <div class="timeline-item__title-row">
              <h2>v{{ item.version.replace(/^v/i, '') }}</h2>
              <UiStatusBadge v-if="item.is_current_platform" label="当前生产版本" tone="info" />
              <span v-for="tag in item.change_tags || []" :key="tag" class="timeline-tag">
                {{ tag }}
              </span>
            </div>
            <time class="timeline-item__date ui-tabular">
              {{ item.released_at || '未标注日期' }}
            </time>
          </header>

          <p class="timeline-item__notes">{{ item.release_notes || '暂无版本说明' }}</p>

          <div v-if="item.assets.length > 0" class="timeline-item__assets">
            <h3>配套资产</h3>
            <ul>
              <li v-for="asset in item.assets" :key="asset.id">
                <div>
                  <strong>{{ asset.display_name }}</strong>
                  <small>{{ asset.asset_kind }}{{ asset.size_bytes ? ` · ${formatSize(asset.size_bytes)}` : '' }}</small>
                </div>
                <button
                  type="button"
                  class="ui-btn"
                  :data-testid="`sdk-download-${asset.id}`"
                  @click="downloadAsset(asset.id)"
                >
                  下载
                </button>
              </li>
            </ul>
          </div>
        </article>
      </li>
    </ol>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'

import UiStatusBadge from '@/components/ui/UiStatusBadge.vue'
import {
  createSdkAssetDownloadToken,
  getPlatformSdkTimeline,
  getSdkAssetDownloadUrl,
} from '@/modules/sdk/services/api/sdk'
import type { PlatformTimelineResponse } from '@/modules/sdk/types/sdk'

const loading = ref(false)
const errorMessage = ref('')
const timeline = ref<PlatformTimelineResponse>({
  package_id: null,
  package_name: '平台 SDK',
  current_version: '',
  items: [],
})

function formatSize(bytes: number) {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1048576) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / 1048576).toFixed(1)} MB`
}

async function loadTimeline() {
  loading.value = true
  errorMessage.value = ''
  try {
    const response = await getPlatformSdkTimeline()
    timeline.value = response.data
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '平台版本时间线加载失败'
  } finally {
    loading.value = false
  }
}

async function downloadAsset(assetId: number) {
  const downloadWindow = window.open('', '_blank')
  if (downloadWindow) {
    downloadWindow.opener = null
  }
  const response = await createSdkAssetDownloadToken(assetId)
  const downloadUrl = getSdkAssetDownloadUrl(assetId, response.data.token)
  if (downloadWindow) {
    downloadWindow.location.href = downloadUrl
    return
  }
  window.location.href = downloadUrl
}

onMounted(() => {
  void loadTimeline()
})
</script>

<style scoped>
.sdk-timeline {
  display: grid;
  gap: 20px;
  padding: 22px 24px;
}

.sdk-timeline__header {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: flex-start;
  gap: 14px;
}

.sdk-timeline__header h1 {
  margin: 0;
  font-size: 24px;
  font-weight: 700;
}

.sdk-timeline__header p {
  margin: 6px 0 0;
  font-size: 13.5px;
  color: var(--portal-muted);
}

.sdk-timeline__meta {
  display: flex;
  align-items: center;
  gap: 10px;
}

.sdk-timeline__state {
  padding: 24px;
  border-radius: var(--portal-radius-md);
  border: 1px dashed var(--portal-border-strong);
  background: var(--portal-surface-subtle);
  color: var(--portal-body);
  font-size: 13.5px;
}

.sdk-timeline__state--error {
  border-color: var(--portal-danger-border);
  background: var(--portal-danger-surface);
  color: var(--portal-danger);
}

.timeline-list {
  display: grid;
  gap: 0;
  margin: 0;
  padding: 0;
  list-style: none;
}

.timeline-item {
  display: grid;
  grid-template-columns: 28px minmax(0, 1fr);
  gap: 12px;
}

.timeline-item__rail {
  position: relative;
  display: flex;
  justify-content: center;
}

.timeline-item__rail::before {
  content: '';
  position: absolute;
  top: 0;
  bottom: 0;
  width: 2px;
  background: var(--portal-border-strong);
}

.timeline-item:first-child .timeline-item__rail::before {
  top: 24px;
}

.timeline-item:last-child .timeline-item__rail::before {
  bottom: calc(100% - 24px);
}

.timeline-item__dot {
  position: relative;
  z-index: 1;
  width: 12px;
  height: 12px;
  margin-top: 18px;
  border-radius: 999px;
  border: 2px solid var(--portal-surface);
  background: var(--portal-muted);
  box-shadow: 0 0 0 2px var(--portal-border-strong);
}

.timeline-item--current .timeline-item__dot {
  background: var(--portal-primary);
  box-shadow: 0 0 0 3px var(--portal-primary-soft);
}

.timeline-item__card {
  display: grid;
  gap: 12px;
  margin-bottom: 16px;
  padding: 16px 18px;
  border: 1px solid var(--portal-border);
  border-radius: var(--portal-radius-lg);
  background: var(--portal-surface);
}

.timeline-item--current .timeline-item__card {
  border-color: var(--portal-primary-border);
  background: linear-gradient(180deg, rgba(23, 92, 211, 0.03) 0%, var(--portal-surface) 38%);
}

.timeline-item__head {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
}

.timeline-item__title-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.timeline-item__title-row h2 {
  margin: 0;
  font-size: 18px;
  font-weight: 800;
}

.timeline-tag {
  padding: 2px 8px;
  border-radius: 6px;
  border: 1px solid var(--portal-border);
  background: var(--portal-surface-soft);
  color: var(--portal-body);
  font-size: 11.5px;
  font-weight: 600;
}

.timeline-item__date {
  font-size: 12.5px;
  color: var(--portal-muted);
}

.timeline-item__notes {
  margin: 0;
  white-space: pre-wrap;
  line-height: 1.65;
  font-size: 13.5px;
  color: var(--portal-body);
}

.timeline-item__assets {
  display: grid;
  gap: 8px;
  padding-top: 10px;
  border-top: 1px solid var(--portal-border);
}

.timeline-item__assets h3 {
  margin: 0;
  font-size: 12.5px;
  font-weight: 700;
  color: var(--portal-muted);
}

.timeline-item__assets ul {
  display: grid;
  gap: 8px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.timeline-item__assets li {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 8px 10px;
  border-radius: var(--portal-radius-sm);
  background: var(--portal-surface-subtle);
}

.timeline-item__assets li > div {
  display: grid;
  gap: 2px;
}

.timeline-item__assets small {
  font-size: 11.5px;
  color: var(--portal-muted);
}
</style>
