<template>
  <section class="app-sdk ui-surface" data-testid="simulation-app-sdk-view">
    <header class="app-sdk__header">
      <div>
        <h1>仿真 App SDK</h1>
        <p>面向第三方与自研应用的 L1 轻量打开 / L2 全任务生命周期接入规范、环境变量约定与 SDK 开发包。</p>
      </div>
      <div class="app-sdk__actions">
        <UiStatusBadge v-if="spec" :label="`规范 v${spec.spec_version}`" tone="info" />
        <button type="button" class="ui-btn" @click="reload">刷新</button>
      </div>
    </header>

    <UiSegmentedTabs
      v-model="activeTab"
      :items="tabs"
      aria-label="仿真 App SDK 分类"
      test-id-prefix="app-sdk-tab"
    />

    <div v-if="activeTab === 'matrix'" class="app-sdk__section">
      <div class="app-sdk__callout">
        <strong>无需手写 manifest.json。</strong>
        完成代码接口适配后，直接前往「仿真 App → 我的应用与上传」，点击「仿真资源 / 仿真 App / 仿真计算工具」卡片，在动态表单内填写字段并上传安装包即可。
      </div>
      <div v-if="spec" class="runtime-grid">
        <article v-for="item in spec.runtime_matrix" :key="item.runtime_kind" class="runtime-card">
          <header>
            <h2>{{ item.title }}</h2>
            <span class="runtime-code">{{ item.runtime_kind }}</span>
          </header>
          <p class="runtime-formats"><strong>上传格式：</strong>{{ item.upload_formats.join(' / ') }}</p>
          <div class="runtime-tier">
            <span class="tier-pill">L1 轻量打开</span>
            <p>{{ item.l1_summary }}</p>
          </div>
          <div class="runtime-tier">
            <span class="tier-pill tier-pill--l2">L2 SDK 管控</span>
            <p>{{ item.l2_summary }}</p>
          </div>
          <p class="runtime-security">安全边界：{{ item.security_note }}</p>
        </article>
      </div>
      <p v-else-if="specError" class="app-sdk__error">{{ specError }}</p>
    </div>

    <div v-else-if="activeTab === 'endpoints'" class="app-sdk__section">
      <div v-if="spec" class="endpoint-list">
        <article v-for="ep in spec.lifecycle_endpoints" :key="ep.path" class="endpoint-card">
          <header class="endpoint-card__head">
            <span class="method-pill">{{ ep.method }}</span>
            <code>{{ ep.path }}</code>
          </header>
          <p>{{ ep.purpose }}</p>
          <div class="endpoint-card__samples">
            <div>
              <small>请求示例</small>
              <pre><code>{{ ep.request_example }}</code></pre>
            </div>
            <div>
              <small>响应示例</small>
              <pre><code>{{ ep.response_example }}</code></pre>
            </div>
          </div>
        </article>
      </div>

      <section v-if="spec" class="sub-panel">
        <h2>本地可执行程序环境变量约定（win_exe / linux_bin）</h2>
        <table class="spec-table">
          <thead>
            <tr>
              <th>环境变量</th>
              <th>说明</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="envVar in spec.local_env_vars" :key="envVar.name">
              <td><code>{{ envVar.name }}</code></td>
              <td>{{ envVar.description }}</td>
            </tr>
          </tbody>
        </table>
      </section>

      <section v-if="spec" class="sub-panel">
        <h2>标准错误码</h2>
        <table class="spec-table">
          <thead>
            <tr>
              <th>错误码</th>
              <th>HTTP</th>
              <th>含义</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="err in spec.error_codes" :key="err.code">
              <td><code>{{ err.code }}</code></td>
              <td class="ui-tabular">{{ err.http }}</td>
              <td>{{ err.meaning }}</td>
            </tr>
          </tbody>
        </table>
      </section>
    </div>

    <div v-else class="app-sdk__section">
      <div class="sdk-downloads">
        <SdkPackageList
          v-model:keyword="sdkStore.keyword"
          :error-message="sdkStore.errorMessage"
          :loading="sdkStore.loading"
          :packages="sdkStore.filteredPackages"
          :selected-package-id="sdkStore.selectedPackageId"
          @select="sdkStore.selectPackage"
        />
        <SdkVersionPanel
          :detail="sdkStore.selectedDetail"
          :error-message="sdkStore.detailErrorMessage"
          :loading="sdkStore.detailLoading"
          @download="downloadAsset"
        />
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'

import UiSegmentedTabs, { type TabItem } from '@/components/ui/UiSegmentedTabs.vue'
import UiStatusBadge from '@/components/ui/UiStatusBadge.vue'
import SdkPackageList from '@/modules/sdk/components/SdkPackageList.vue'
import SdkVersionPanel from '@/modules/sdk/components/SdkVersionPanel.vue'
import {
  createSdkAssetDownloadToken,
  getSdkAssetDownloadUrl,
  getSimulationAppSdkSpec,
} from '@/modules/sdk/services/api/sdk'
import { useSdkStore } from '@/modules/sdk/stores/sdk'
import type { SimulationAppSdkSpecResponse } from '@/modules/sdk/types/sdk'

const sdkStore = useSdkStore()
const spec = ref<SimulationAppSdkSpecResponse | null>(null)
const specError = ref('')
const activeTab = ref('matrix')

const tabs: TabItem[] = [
  { value: 'matrix', label: '接入矩阵与 L1/L2' },
  { value: 'endpoints', label: '生命周期接口规范' },
  { value: 'packages', label: 'SDK 开发包下载' },
]

async function loadSpec() {
  specError.value = ''
  try {
    const response = await getSimulationAppSdkSpec()
    spec.value = response.data
  } catch (error) {
    specError.value = error instanceof Error ? error.message : '加载接入规范失败'
  }
}

async function reload() {
  await Promise.all([sdkStore.loadPackages('simulation_app'), loadSpec()])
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
  void reload()
})
</script>

<style scoped>
.app-sdk {
  display: grid;
  gap: 18px;
  padding: 22px 24px;
}

.app-sdk__header {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: flex-start;
  gap: 14px;
}

.app-sdk__header h1 {
  margin: 0;
  font-size: 24px;
  font-weight: 700;
}

.app-sdk__header p {
  margin: 6px 0 0;
  font-size: 13.5px;
  color: var(--portal-muted);
}

.app-sdk__actions {
  display: flex;
  align-items: center;
  gap: 10px;
}

.app-sdk__section {
  display: grid;
  gap: 16px;
}

.app-sdk__callout {
  padding: 12px 14px;
  border-radius: var(--portal-radius-md);
  border: 1px solid var(--portal-primary-border);
  background: var(--portal-primary-soft);
  color: var(--portal-ink);
  font-size: 13px;
  line-height: 1.55;
}

.runtime-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 14px;
}

@media (max-width: 900px) {
  .runtime-grid {
    grid-template-columns: 1fr;
  }
}

.runtime-card {
  display: grid;
  gap: 10px;
  padding: 16px;
  border: 1px solid var(--portal-border);
  border-radius: var(--portal-radius-lg);
  background: var(--portal-surface);
}

.runtime-card header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
}

.runtime-card h2 {
  margin: 0;
  font-size: 15.5px;
  font-weight: 700;
}

.runtime-code {
  padding: 2px 7px;
  border-radius: 5px;
  background: var(--portal-surface-soft);
  color: var(--portal-primary);
  font-family: Consolas, monospace;
  font-size: 11.5px;
  font-weight: 700;
}

.runtime-formats {
  margin: 0;
  font-size: 12.5px;
  color: var(--portal-body);
}

.runtime-tier {
  display: grid;
  gap: 4px;
  padding: 10px;
  border-radius: var(--portal-radius-sm);
  background: var(--portal-surface-subtle);
}

.runtime-tier p {
  margin: 0;
  font-size: 12.5px;
  line-height: 1.55;
  color: var(--portal-body);
}

.tier-pill {
  width: fit-content;
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--portal-surface-soft);
  color: var(--portal-ink);
  font-size: 11px;
  font-weight: 700;
}

.tier-pill--l2 {
  background: var(--portal-primary-soft);
  color: var(--portal-primary);
}

.runtime-security {
  margin: 0;
  font-size: 12px;
  color: var(--portal-warning);
}

.endpoint-list {
  display: grid;
  gap: 12px;
}

.endpoint-card {
  display: grid;
  gap: 8px;
  padding: 14px 16px;
  border: 1px solid var(--portal-border);
  border-radius: var(--portal-radius-md);
  background: var(--portal-surface);
}

.endpoint-card__head {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.method-pill {
  padding: 2px 8px;
  border-radius: 5px;
  background: var(--portal-primary);
  color: #fff;
  font-family: Consolas, monospace;
  font-size: 11px;
  font-weight: 700;
}

.endpoint-card p {
  margin: 0;
  font-size: 13px;
  color: var(--portal-body);
}

.endpoint-card__samples {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

@media (max-width: 820px) {
  .endpoint-card__samples {
    grid-template-columns: 1fr;
  }
}

.endpoint-card__samples small {
  display: block;
  margin-bottom: 4px;
  font-size: 11.5px;
  color: var(--portal-muted);
}

.endpoint-card__samples pre {
  margin: 0;
  padding: 10px;
  border-radius: var(--portal-radius-sm);
  background: #0f172a;
  color: #e2e8f0;
  font-size: 11.5px;
  overflow-x: auto;
}

.sub-panel {
  display: grid;
  gap: 10px;
}

.sub-panel h2 {
  margin: 0;
  font-size: 16px;
  font-weight: 700;
}

.spec-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
}

.spec-table th,
.spec-table td {
  padding: 9px 12px;
  border-bottom: 1px solid var(--portal-border);
  text-align: left;
}

.spec-table th {
  background: var(--portal-surface-subtle);
  color: var(--portal-muted);
  font-weight: 600;
}

.sdk-downloads {
  display: grid;
  grid-template-columns: minmax(240px, 320px) 1fr;
  gap: 20px;
}

@media (max-width: 820px) {
  .sdk-downloads {
    grid-template-columns: 1fr;
  }
}

.app-sdk__error {
  margin: 0;
  color: var(--portal-danger);
}
</style>
