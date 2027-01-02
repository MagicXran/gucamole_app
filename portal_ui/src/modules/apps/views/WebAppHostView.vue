<template>
  <section class="app-host" data-testid="web-app-host-view">
    <header class="app-host__bar">
      <div class="app-host__left">
        <button type="button" class="ui-btn" @click="router.push('/apps')">← 返回仿真 App</button>
        <strong>{{ launchCtx?.app_name || '加载应用中...' }}</strong>
        <UiStatusBadge
          v-if="launchCtx"
          :label="hostBadgeLabel"
          :tone="hostBadgeTone"
        />
      </div>
      <div class="app-host__right">
        <button
          v-if="isSdkDrawerCapable"
          type="button"
          class="ui-btn ui-btn--primary"
          data-testid="toggle-task-drawer"
          @click="drawerOpen = !drawerOpen"
        >
          {{ drawerOpen ? '隐藏任务监控' : `任务监控 (${tasks.length})` }}
        </button>
        <a
          v-if="launchCtx?.launch_url"
          class="ui-btn"
          :href="launchCtx.launch_url"
          target="_blank"
          rel="noopener noreferrer"
        >
          新窗口打开
        </a>
      </div>
    </header>

    <div v-if="errorMessage" class="app-host__error" role="alert">{{ errorMessage }}</div>
    <div v-else class="app-host__stage" :class="{ 'app-host__stage--with-drawer': drawerOpen }">
      <div
        v-if="launchCtx?.runtime_kind === 'win_exe' || launchCtx?.runtime_kind === 'linux_bin'"
        class="app-host__external"
        data-testid="win-exe-monitor-card"
      >
        <h2>
          {{ launchCtx.app_name }}（{{ launchCtx.runtime_kind === 'linux_bin' ? 'Linux 受限容器宿主' : 'Windows 远程执行宿主' }}）
        </h2>
        <p v-if="launchCtx.runtime_kind === 'linux_bin'">
          本应用在门户受限 Linux 容器中运行（硬限 CPU/内存/PID 配额），右侧实时同步运行日志、归档产物与取消信号。
        </p>
        <p v-else>
          本应用通过独立远程会话窗口运行，右侧实时同步任务进度、日志、产物与取消信号。
        </p>
        <button type="button" class="ui-btn ui-btn--primary" @click="relaunchWinExe">
          {{ launchCtx.runtime_kind === 'linux_bin' ? '重新运行 / 打开 Linux 窗口' : '启动 / 重新打开远程窗口' }}
        </button>
      </div>
      <div
        v-else-if="launchCtx?.open_mode === 'new_tab' && launchCtx?.launch_url"
        class="app-host__external"
        data-testid="external-new-tab-card"
      >
        <h2>{{ launchCtx.app_name }}（独立新标签页运行）</h2>
        <p>该应用配置为独立新标签页打开，避免第三方站点禁止 iframe 嵌套；点击下方按钮携带免登码直接跳转，右侧保持实时任务监控。</p>
        <a
          class="ui-btn ui-btn--primary"
          :href="launchCtx.launch_url"
          target="_blank"
          rel="noopener noreferrer"
          data-testid="external-open-link"
        >
          立即在新标签页打开应用
        </a>
      </div>
      <iframe
        v-else-if="launchCtx?.launch_url"
        ref="frameRef"
        class="app-host__frame"
        :src="launchCtx.launch_url"
        sandbox="allow-scripts allow-same-origin allow-forms allow-downloads allow-popups"
        title="仿真 App 运行沙箱"
      />
      <aside v-if="drawerOpen" class="task-drawer" data-testid="app-task-lifecycle-drawer">
        <header class="task-drawer__head">
          <h2>任务生命周期监控</h2>
          <button type="button" class="ui-btn" @click="loadTasks">刷新</button>
        </header>
        <p v-if="tasks.length === 0" class="task-drawer__empty">暂无运行记录</p>
        <article v-for="task in tasks" :key="task.task_id" class="task-item">
          <div class="task-item__top">
            <strong>{{ task.stage_label || task.status }}</strong>
            <span class="ui-tabular">{{ task.progress_percent }}%</span>
          </div>
          <div class="task-bar">
            <div class="task-bar__fill" :style="{ width: `${task.progress_percent}%` }" />
          </div>
          <small class="mono">{{ task.task_id }} · {{ task.status }}</small>
          <div class="task-item__actions">
            <button
              v-if="['submitted', 'queued', 'preparing', 'running', 'uploading'].includes(task.status)"
              type="button"
              class="ui-btn"
              :data-testid="`cancel-task-${task.task_id}`"
              @click="cancelTask(task.task_id)"
            >
              取消任务
            </button>
            <button
              type="button"
              class="ui-btn"
              @click="openTaskDetail(task.task_id)"
            >
              日志与产物
            </button>
          </div>
        </article>

        <section v-if="activeDetail" class="task-detail">
          <h3>日志（{{ activeDetail.task_id }}）</h3>
          <pre class="task-logs">{{ formatLogs(activeDetail.logs) }}</pre>
          <h3>产物</h3>
          <ul class="task-artifacts">
            <li v-if="activeDetail.artifacts.length === 0">暂无产物</li>
            <li v-for="art in activeDetail.artifacts" :key="art.id">
              <span>{{ art.display_name }}</span>
              <RouterLink
                v-if="art.relative_path && /\.(vtk|vtp|vtu)$/i.test(art.display_name)"
                :to="`/viewer?path=${encodeURIComponent(art.relative_path)}`"
              >
                3D 预览
              </RouterLink>
            </li>
          </ul>
        </section>
      </aside>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'

import UiStatusBadge from '@/components/ui/UiStatusBadge.vue'
import { launchUserApp } from '@/modules/apps/services/api/userApps'
import { renderGuacamoleWindow } from '@/modules/compute/services/launch'
import http from '@/services/http'

const SDK_CHANNEL = 'nercar-app-sdk-v1'

type LaunchContext = {
  app_id: number
  app_name: string
  business_category?: string
  runtime_kind: string
  integration_tier: string
  sdk_mode?: string
  sdk_status?: string
  open_mode: string
  launch_url: string
  target_origin: string
}

type TaskRow = {
  task_id: string
  status: string
  progress_percent: number
  stage_label: string
}

type TaskDetail = TaskRow & {
  logs: Array<{ seq_no: number; level: string; message: string }>
  artifacts: Array<{ id: number; display_name: string; relative_path?: string | null }>
}

const route = useRoute()
const router = useRouter()
const appId = Number(route.params.appId || 0)
const frameRef = ref<HTMLIFrameElement | null>(null)
const launchCtx = ref<LaunchContext | null>(null)
const errorMessage = ref('')
const drawerOpen = ref(false)
const runtimeSdkVerified = ref(false)
const tasks = ref<TaskRow[]>([])
const activeDetail = ref<TaskDetail | null>(null)
let taskPollTimer: ReturnType<typeof setInterval> | null = null
let sdkVerifyReported = false

const isSdkDrawerCapable = computed(() => {
  if (!launchCtx.value) return false
  return (
    runtimeSdkVerified.value ||
    launchCtx.value.integration_tier === 'tier2_sdk' ||
    launchCtx.value.sdk_status === 'l2_verified' ||
    launchCtx.value.runtime_kind === 'linux_bin'
  )
})

const hostBadgeLabel = computed(() => {
  if (runtimeSdkVerified.value || launchCtx.value?.sdk_status === 'l2_verified') return 'L2 SDK 受控'
  if (launchCtx.value?.integration_tier === 'tier2_sdk' || launchCtx.value?.sdk_status === 'l2_detected') return 'L2 SDK 待验'
  return 'L1 轻量打开'
})

const hostBadgeTone = computed<'info' | 'neutral' | 'success'>(() => {
  if (runtimeSdkVerified.value || launchCtx.value?.sdk_status === 'l2_verified') return 'success'
  if (launchCtx.value?.integration_tier === 'tier2_sdk' || launchCtx.value?.sdk_status === 'l2_detected') return 'info'
  return 'neutral'
})

function ensureTaskPolling() {
  if (taskPollTimer) return
  drawerOpen.value = true
  void loadTasks()
  taskPollTimer = setInterval(() => {
    void loadTasks()
    if (activeDetail.value?.task_id) {
      void openTaskDetail(activeDetail.value.task_id)
    }
  }, 3000)
}

function activateRuntimeSdkIfAllowed() {
  if (!launchCtx.value) return
  if (launchCtx.value.business_category === 'compute_tool') return
  if (launchCtx.value.sdk_mode === 'disabled') return
  runtimeSdkVerified.value = true
  ensureTaskPolling()
  if (!sdkVerifyReported) {
    sdkVerifyReported = true
    void http.post(`/api/app-sdk/v1/apps/${appId}/sdk-verified`).catch(() => {
      // ignore non-blocking status upgrade failure
    })
  }
}

async function relaunchWinExe() {
  const popup = window.open('', '_blank')
  try {
    const res = await launchUserApp(appId)
    if (res.data.redirect_url) {
      if (popup) {
        renderGuacamoleWindow(popup, launchCtx.value?.app_name || '远程应用', res.data.redirect_url)
      } else {
        throw new Error('弹窗被浏览器拦截，请允许本站弹出窗口')
      }
    } else if (popup) {
      popup.close()
    }
    await loadTasks()
  } catch (error) {
    if (popup) popup.close()
    errorMessage.value = error instanceof Error ? error.message : '远程应用启动失败'
  }
}

function formatLogs(logs: TaskDetail['logs']) {
  if (!logs || logs.length === 0) return '暂无日志'
  return logs.map((l) => `[#${l.seq_no}] [${l.level}] ${l.message}`).join('\n')
}

async function loadTasks() {
  try {
    const res = await http.get<{ items: TaskRow[] }>('/api/app-sdk/v1/tasks', { params: { app_id: appId } })
    tasks.value = res.data.items || []
  } catch {
    tasks.value = []
  }
}

async function openTaskDetail(taskId: string) {
  const res = await http.get<TaskDetail>(`/api/app-sdk/v1/tasks/${taskId}`)
  activeDetail.value = res.data
}

async function cancelTask(taskId: string) {
  await http.post(`/api/app-sdk/v1/tasks/${taskId}/cancel`)
  if (frameRef.value?.contentWindow && launchCtx.value?.target_origin) {
    frameRef.value.contentWindow.postMessage(
      { channel: SDK_CHANNEL, type: 'event', action: 'nercar:task:cancel', payload: { task_id: taskId } },
      launchCtx.value.target_origin,
    )
  }
  await loadTasks()
}

async function handleBridgeMessage(event: MessageEvent) {
  const msg = event.data
  if (!msg || msg.channel !== SDK_CHANNEL || msg.type !== 'request') return
  // 严格校验消息来源窗口与跨源 origin，防止第三方页面伪造指令
  if (!launchCtx.value || event.source !== frameRef.value?.contentWindow) return
  if (launchCtx.value.target_origin && event.origin !== launchCtx.value.target_origin) return

  const reply = (ok: boolean, data?: unknown, error?: string) => {
    ;(event.source as Window | null)?.postMessage(
      { channel: SDK_CHANNEL, type: 'response', id: msg.id, ok, data, error },
      event.origin,
    )
  }

  try {
    const p = msg.payload || {}
    if (msg.action === 'init') {
      activateRuntimeSdkIfAllowed()
      reply(true, { app_id: appId, sdk_version: '1.0.0' })
    } else if (msg.action === 'task.create') {
      activateRuntimeSdkIfAllowed()
      const res = await http.post('/api/app-sdk/v1/tasks', { ...p, app_id: appId })
      await loadTasks()
      reply(true, res.data)
    } else if (msg.action === 'task.progress') {
      const res = await http.post(`/api/app-sdk/v1/tasks/${p.task_id}/progress`, p)
      await loadTasks()
      reply(true, res.data)
    } else if (msg.action === 'task.logs') {
      const res = await http.post(`/api/app-sdk/v1/tasks/${p.task_id}/logs`, { items: p.items || [] })
      reply(true, res.data)
    } else if (msg.action === 'task.artifact') {
      const res = await http.post(`/api/app-sdk/v1/tasks/${p.task_id}/artifacts`, p)
      reply(true, res.data)
    } else if (msg.action === 'task.complete') {
      const res = await http.post(`/api/app-sdk/v1/tasks/${p.task_id}/complete`, p)
      await loadTasks()
      reply(true, res.data)
    } else if (msg.action === 'task.fail') {
      const res = await http.post(`/api/app-sdk/v1/tasks/${p.task_id}/fail`, p)
      await loadTasks()
      reply(true, res.data)
    } else if (msg.action === 'workspace.list') {
      const res = await http.get('/api/app-sdk/v1/workspace/list', { params: { path: p.path || '' } })
      reply(true, res.data)
    } else {
      reply(false, undefined, `未知动作: ${msg.action}`)
    }
  } catch (error) {
    reply(false, undefined, error instanceof Error ? error.message : '宿主调用失败')
  }
}

onMounted(async () => {
  window.addEventListener('message', handleBridgeMessage)
  try {
    const res = await http.post<LaunchContext>('/api/app-sdk/v1/auth/issue-launch-code', { app_id: appId })
    launchCtx.value = res.data
    if (
      res.data.integration_tier === 'tier2_sdk' ||
      res.data.sdk_status === 'l2_verified' ||
      res.data.runtime_kind === 'linux_bin'
    ) {
      ensureTaskPolling()
    }
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '无法获取应用启动上下文'
  }
})

onBeforeUnmount(() => {
  window.removeEventListener('message', handleBridgeMessage)
  if (taskPollTimer) {
    clearInterval(taskPollTimer)
    taskPollTimer = null
  }
})
</script>

<style scoped>
.app-host {
  display: grid;
  grid-template-rows: auto minmax(0, 1fr);
  min-height: calc(100vh - 120px);
  gap: 10px;
}

.app-host__bar {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  padding: 10px 14px;
  border: 1px solid var(--portal-border);
  border-radius: var(--portal-radius-md);
  background: var(--portal-surface);
}

.app-host__left,
.app-host__right {
  display: flex;
  align-items: center;
  gap: 10px;
}

.app-host__error {
  padding: 20px;
  border: 1px solid var(--portal-danger-border);
  border-radius: var(--portal-radius-md);
  background: var(--portal-danger-surface);
  color: var(--portal-danger);
}

.app-host__stage {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 12px;
  min-height: 540px;
}

.app-host__stage--with-drawer {
  grid-template-columns: minmax(0, 1fr) 340px;
}

.app-host__frame {
  width: 100%;
  height: 100%;
  min-height: 540px;
  border: 1px solid var(--portal-border);
  border-radius: var(--portal-radius-md);
  background: #fff;
}

.app-host__external {
  display: grid;
  align-content: center;
  justify-items: start;
  gap: 12px;
  min-height: 420px;
  padding: 28px 32px;
  border: 1px dashed var(--portal-border-strong);
  border-radius: var(--portal-radius-md);
  background: var(--portal-surface-subtle);
}

.app-host__external h2 {
  margin: 0;
  font-size: 18px;
}

.app-host__external p {
  margin: 0;
  max-width: 620px;
  font-size: 13.5px;
  color: var(--portal-muted);
}

.task-drawer {
  display: grid;
  align-content: start;
  gap: 10px;
  padding: 14px;
  border: 1px solid var(--portal-border);
  border-radius: var(--portal-radius-md);
  background: var(--portal-surface);
  overflow-y: auto;
}

.task-drawer__head {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.task-drawer__head h2 {
  margin: 0;
  font-size: 15px;
}

.task-drawer__empty {
  color: var(--portal-muted);
  font-size: 13px;
}

.task-item {
  display: grid;
  gap: 6px;
  padding: 10px;
  border: 1px solid var(--portal-border);
  border-radius: var(--portal-radius-sm);
  background: var(--portal-surface-subtle);
}

.task-item__top {
  display: flex;
  justify-content: space-between;
  font-size: 13px;
}

.task-bar {
  height: 6px;
  border-radius: 999px;
  background: var(--portal-border);
  overflow: hidden;
}

.task-bar__fill {
  height: 100%;
  background: var(--portal-primary);
}

.mono {
  font-family: Consolas, monospace;
  font-size: 11px;
  color: var(--portal-muted);
}

.task-item__actions {
  display: flex;
  gap: 6px;
}

.task-detail h3 {
  margin: 8px 0 4px;
  font-size: 13px;
}

.task-logs {
  max-height: 180px;
  overflow: auto;
  margin: 0;
  padding: 8px;
  border-radius: var(--portal-radius-sm);
  background: #0f172a;
  color: #e2e8f0;
  font-size: 11px;
}

.task-artifacts {
  margin: 0;
  padding: 0;
  list-style: none;
  display: grid;
  gap: 6px;
  font-size: 12.5px;
}

.task-artifacts li {
  display: flex;
  justify-content: space-between;
  align-items: center;
}
</style>
