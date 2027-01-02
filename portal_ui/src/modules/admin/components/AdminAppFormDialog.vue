<template>
  <div v-if="open" class="admin-app-dialog">
    <div class="admin-app-dialog__panel">
      <header class="admin-app-dialog__header">
        <div>
          <h2>{{ mode === 'edit' ? '编辑运行实例' : '新建运行实例' }}</h2>
          <p>按旧后台完整参数来，别再把 RDP 配置剁成半截。</p>
        </div>
        <button type="button" @click="$emit('close')">关闭</button>
      </header>

      <p v-if="localError" class="admin-app-dialog__warning">{{ localError }}</p>

      <section class="admin-app-dialog__section">
        <h3>基础信息</h3>
        <div class="admin-app-dialog__grid">
          <label><span>名称</span><input v-model="form.name" data-testid="admin-app-name"></label>
          <label>
            <span>分类</span>
            <select v-model="form.app_kind" data-testid="admin-app-kind">
              <option value="commercial_software">商业软件</option>
              <option value="simulation_app">仿真APP</option>
              <option value="compute_tool">计算工具</option>
            </select>
          </label>
          <label>
            <span>访问安全模式</span>
            <select v-model="form.security_mode" data-testid="admin-app-security-mode">
              <option value="restricted_remoteapp">一般限制 RemoteApp</option>
              <option value="admin_desktop">管理员桌面</option>
            </select>
          </label>
          <label><span>图标</span><input v-model="form.icon" data-testid="admin-app-icon"></label>
          <label>
            <span>协议</span>
            <select v-model="form.protocol" data-testid="admin-app-protocol">
              <option value="rdp">RDP</option>
            </select>
          </label>
          <label><span>主机</span><input v-model="form.hostname" data-testid="admin-app-hostname"></label>
          <label><span>端口</span><input v-model.number="form.port" type="number" min="1" max="65535" data-testid="admin-app-port"></label>
          <label>
            <span>容量池</span>
            <select v-model="form.pool_id" data-testid="admin-app-pool">
              <option :value="null">独立运行（不加入容量池）</option>
              <option v-for="pool in pools" :key="pool.id" :value="pool.id">{{ pool.name }}</option>
            </select>
          </label>
          <label><span>成员并发上限</span><input v-model.number="form.member_max_concurrent" type="number" min="1" data-testid="admin-app-member-max"></label>
          <label class="admin-app-dialog__checkbox">
            <input v-model="form.is_active" type="checkbox" data-testid="admin-app-active">
            <span>启用</span>
          </label>
        </div>
      </section>

      <section class="admin-app-dialog__section">
        <h3>连接认证</h3>
        <div class="admin-app-dialog__grid">
          <label><span>RDP 用户名</span><input v-model="form.rdp_username" data-testid="admin-app-rdp-username"></label>
          <label><span>RDP 密码</span><input v-model="form.rdp_password" type="password" autocomplete="new-password" data-testid="admin-app-rdp-password"></label>
          <label><span>域名</span><input v-model="form.domain" data-testid="admin-app-domain"></label>
          <label>
            <span>安全模式</span>
            <select v-model="form.security" data-testid="admin-app-security">
              <option value="nla">nla</option>
              <option value="tls">tls</option>
              <option value="rdp">rdp</option>
              <option value="any">any</option>
            </select>
          </label>
          <label class="admin-app-dialog__checkbox">
            <input v-model="form.ignore_cert" type="checkbox" data-testid="admin-app-ignore-cert">
            <span>忽略证书错误</span>
          </label>
        </div>
      </section>

      <section class="admin-app-dialog__section">
        <h3>RemoteApp 启动</h3>
        <div class="admin-app-dialog__grid">
          <label><span>RemoteApp</span><input v-model="form.remote_app" placeholder="如 ||notepad" data-testid="admin-app-remote-app"></label>
          <label><span>工作目录</span><input v-model="form.remote_app_dir" placeholder="默认 \\tsclient\UserSpace（用户空间）；Fluent 等拒绝 UNC 的软件请用 C:\Users\Public\Documents 或映射盘 U:\" data-testid="admin-app-remote-dir"></label>
          <label class="admin-app-dialog__wide"><span>命令参数</span><input v-model="form.remote_app_args" data-testid="admin-app-remote-args"></label>
        </div>
        <p class="admin-app-dialog__hint">
          新增软件默认工作目录为隔离共享盘 <code>\\tsclient\UserSpace</code>。拒绝 UNC 路径的 CAE 软件（如 Fluent 2021 R1 会弹出 Map Current Working Directory?）请设为本地目录 <code>C:\Users\Public\Documents</code>（或在主机启用盘符映射后设为 <code>U:\</code>），并在软件内通过 <code>U:</code> 盘导入/保存文件以便在门户下载。一般限制会强制关闭浏览器传输、打印和麦克风；剪贴板由下方开关单独控制。
        </p>
      </section>

      <details class="admin-app-dialog__details">
        <summary>高级 RDP 参数</summary>
        <div class="admin-app-dialog__details-body">
          <section class="admin-app-dialog__subsection">
            <h4>显示与性能</h4>
            <div class="admin-app-dialog__grid">
              <label>
                <span>色深</span>
                <select v-model="form.color_depth" data-testid="admin-app-color-depth">
                  <option :value="null">自动</option>
                  <option :value="8">8 位 (256色)</option>
                  <option :value="16">16 位 (高彩)</option>
                  <option :value="24">24 位 (真彩)</option>
                </select>
              </label>
              <label>
                <span>缩放模式</span>
                <select v-model="form.resize_method" data-testid="admin-app-resize-method">
                  <option value="display-update">display-update</option>
                  <option value="reconnect">reconnect</option>
                </select>
              </label>
              <label class="admin-app-dialog__checkbox"><input v-model="form.disable_gfx" type="checkbox" data-testid="admin-app-disable-gfx"><span>禁用 GFX Pipeline（推荐）</span></label>
              <label class="admin-app-dialog__checkbox"><input v-model="form.enable_wallpaper" type="checkbox" data-testid="admin-app-enable-wallpaper"><span>显示桌面壁纸</span></label>
              <label class="admin-app-dialog__checkbox"><input v-model="form.enable_font_smoothing" type="checkbox" data-testid="admin-app-enable-font-smoothing"><span>字体平滑 (ClearType)</span></label>
            </div>
          </section>

          <section class="admin-app-dialog__subsection">
            <h4>安全与剪贴板</h4>
            <div class="admin-app-dialog__grid">
              <label class="admin-app-dialog__checkbox"><input v-model="form.disable_copy" type="checkbox" data-testid="admin-app-disable-copy"><span>禁止远程 → 本地复制</span></label>
              <label class="admin-app-dialog__checkbox"><input v-model="form.disable_paste" type="checkbox" data-testid="admin-app-disable-paste"><span>禁止本地 → 远程粘贴</span></label>
            </div>
          </section>

          <section class="admin-app-dialog__subsection">
            <h4>文件传输通道</h4>
            <div class="admin-app-dialog__grid">
              <label>
                <span>浏览器下载通道</span>
                <select v-model="form.disable_download" data-testid="admin-app-disable-download">
                  <option :value="null">继承全局</option>
                  <option :value="1">强制禁用</option>
                  <option :value="0">强制允许</option>
                </select>
              </label>
              <label>
                <span>浏览器上传通道</span>
                <select v-model="form.disable_upload" data-testid="admin-app-disable-upload">
                  <option :value="null">继承全局</option>
                  <option :value="1">强制禁用</option>
                  <option :value="0">强制允许</option>
                </select>
              </label>
            </div>
            <p class="admin-app-dialog__hint">继承全局=跟随系统配置；强制允许会覆盖全局禁用。</p>
          </section>

          <section class="admin-app-dialog__subsection">
            <h4>音频与设备</h4>
            <div class="admin-app-dialog__grid">
              <label class="admin-app-dialog__checkbox"><input v-model="form.enable_audio" type="checkbox" data-testid="admin-app-enable-audio"><span>音频输出</span></label>
              <label class="admin-app-dialog__checkbox"><input v-model="form.enable_audio_input" type="checkbox" data-testid="admin-app-enable-audio-input"><span>麦克风输入</span></label>
              <label class="admin-app-dialog__checkbox"><input v-model="form.enable_printing" type="checkbox" data-testid="admin-app-enable-printing"><span>虚拟打印机 (PDF)</span></label>
            </div>
          </section>

          <section class="admin-app-dialog__subsection">
            <h4>本地化</h4>
            <div class="admin-app-dialog__grid">
              <label>
                <span>时区</span>
                <select v-model="form.timezone" data-testid="admin-app-timezone">
                  <option :value="null">自动</option>
                  <option value="Asia/Shanghai">Asia/Shanghai</option>
                  <option value="Asia/Hong_Kong">Asia/Hong_Kong</option>
                  <option value="Asia/Taipei">Asia/Taipei</option>
                  <option value="Asia/Tokyo">Asia/Tokyo</option>
                  <option value="Asia/Seoul">Asia/Seoul</option>
                  <option value="UTC">UTC</option>
                  <option value="America/New_York">America/New_York</option>
                  <option value="Europe/London">Europe/London</option>
                </select>
              </label>
              <label>
                <span>键盘布局</span>
                <select v-model="form.keyboard_layout" data-testid="admin-app-keyboard-layout">
                  <option :value="null">自动</option>
                  <option value="en-us-qwerty">English (US)</option>
                  <option value="ja-jp-qwerty">日本語</option>
                  <option value="de-de-qwertz">Deutsch</option>
                  <option value="fr-fr-azerty">Français</option>
                  <option value="zh-cn-qwerty">中文</option>
                  <option value="ko-kr">한국어</option>
                </select>
              </label>
            </div>
          </section>
        </div>
      </details>

      <footer class="admin-app-dialog__actions">
        <button type="button" @click="$emit('close')">取消</button>
        <button type="button" data-testid="admin-app-submit" :disabled="saving" @click="handleSubmit">
          {{ saving ? '保存中...' : '保存' }}
        </button>
      </footer>
    </div>
  </div>
</template>

<script setup lang="ts">
import { reactive, ref, watch } from 'vue'

import type {
  AdminAppFormPayload,
  AdminAppRecord,
  AdminPoolRecord,
  ColorDepth,
  TransferPolicy,
} from '@/modules/admin/types/apps'

const props = defineProps<{
  open: boolean
  mode: 'create' | 'edit'
  saving: boolean
  pools: AdminPoolRecord[]
  initialApp: AdminAppRecord | null
}>()

const emit = defineEmits<{
  close: []
  submit: [{ appId: number | null; payload: AdminAppFormPayload }]
}>()

const localError = ref('')

function defaultForm(): AdminAppFormPayload {
  return {
    name: '',
    icon: 'desktop',
    app_kind: 'commercial_software',
    protocol: 'rdp',
    hostname: '',
    port: 3389,
    rdp_username: '',
    rdp_password: '',
    domain: '',
    security: 'nla',
    ignore_cert: true,
    remote_app: '',
    remote_app_dir: '\\\\tsclient\\UserSpace',
    remote_app_args: '',
    security_mode: 'restricted_remoteapp',
    color_depth: null,
    disable_gfx: true,
    resize_method: 'display-update',
    enable_wallpaper: false,
    enable_font_smoothing: true,
    disable_copy: false,
    disable_paste: false,
    enable_audio: true,
    enable_audio_input: false,
    enable_printing: false,
    disable_download: null,
    disable_upload: null,
    timezone: null,
    keyboard_layout: null,
    pool_id: null,
    member_max_concurrent: 1,
    is_active: true,
  }
}

const form = reactive<AdminAppFormPayload>(defaultForm())

function normalizeColorDepth(value: unknown): ColorDepth {
  const depth = Number(value)
  return depth === 8 || depth === 16 || depth === 24 ? depth : null
}

function normalizeTransferPolicy(value: unknown): TransferPolicy {
  if (value === 1 || value === '1' || value === true) return 1
  if (value === 0 || value === '0' || value === false) return 0
  return null
}

function normalizePositiveId(value: unknown): number | null {
  const id = Number(value)
  return Number.isInteger(id) && id > 0 ? id : null
}

function trimText(value: unknown) {
  return String(value ?? '').trim()
}

function nullableText(value: unknown) {
  const text = trimText(value)
  return text || null
}

function hydrateForm(app: AdminAppRecord | null) {
  Object.assign(form, defaultForm(), {
    name: app?.name || '',
    icon: app?.icon || 'desktop',
    app_kind: app?.app_kind || 'commercial_software',
    protocol: app?.protocol || 'rdp',
    hostname: app?.hostname || '',
    port: app?.port || 3389,
    rdp_username: app?.rdp_username || '',
    rdp_password: app?.rdp_password || '',
    domain: app?.domain || '',
    security: app?.security || 'nla',
    ignore_cert: app?.ignore_cert ?? true,
    remote_app: app?.remote_app || '',
    remote_app_dir: app ? (app.remote_app_dir || '') : '\\\\tsclient\\UserSpace',
    remote_app_args: app?.remote_app_args || '',
    security_mode: app?.security_mode || 'restricted_remoteapp',
    color_depth: normalizeColorDepth(app?.color_depth),
    disable_gfx: app?.disable_gfx ?? true,
    resize_method: app?.resize_method || 'display-update',
    enable_wallpaper: app?.enable_wallpaper ?? false,
    enable_font_smoothing: app?.enable_font_smoothing ?? true,
    disable_copy: app?.disable_copy ?? false,
    disable_paste: app?.disable_paste ?? false,
    enable_audio: app?.enable_audio ?? true,
    enable_audio_input: app?.enable_audio_input ?? false,
    enable_printing: app?.enable_printing ?? false,
    disable_download: normalizeTransferPolicy(app?.disable_download),
    disable_upload: normalizeTransferPolicy(app?.disable_upload),
    timezone: app?.timezone || null,
    keyboard_layout: app?.keyboard_layout || null,
    pool_id: app?.pool_id ?? null,
    member_max_concurrent: app?.member_max_concurrent || 1,
    is_active: app?.is_active ?? true,
  })
  localError.value = ''
}

watch(
  () => [props.open, props.initialApp] as const,
  ([open]) => {
    if (!open) return
    hydrateForm(props.initialApp)
  },
  { immediate: true },
)

function handleSubmit() {
  localError.value = ''
  if (!trimText(form.name) || !trimText(form.hostname)) {
    localError.value = '名称和主机为必填项'
    return
  }
  if (form.security_mode !== 'admin_desktop' && !trimText(form.remote_app)) {
    localError.value = '一般限制 RemoteApp 必须填写 RemoteApp'
    return
  }

  emit('submit', {
    appId: props.initialApp?.id ?? null,
    payload: {
      ...form,
      name: trimText(form.name),
      icon: trimText(form.icon) || 'desktop',
      protocol: trimText(form.protocol) || 'rdp',
      hostname: trimText(form.hostname),
      port: Number(form.port) || 3389,
      rdp_username: trimText(form.rdp_username),
      rdp_password: String(form.rdp_password ?? ''),
      domain: trimText(form.domain),
      security: trimText(form.security) || 'nla',
      remote_app: trimText(form.remote_app),
      remote_app_dir: trimText(form.remote_app_dir),
      remote_app_args: trimText(form.remote_app_args),
      color_depth: normalizeColorDepth(form.color_depth),
      resize_method: form.resize_method === 'reconnect' ? 'reconnect' : 'display-update',
      disable_download: normalizeTransferPolicy(form.disable_download),
      disable_upload: normalizeTransferPolicy(form.disable_upload),
      timezone: nullableText(form.timezone),
      keyboard_layout: nullableText(form.keyboard_layout),
      pool_id: normalizePositiveId(form.pool_id),
      member_max_concurrent: Number(form.member_max_concurrent) || 1,
    },
  })
}
</script>

<style scoped>
.admin-app-dialog {
  position: fixed;
  inset: 0;
  display: grid;
  place-items: center;
  background: rgba(10, 11, 13, 0.52);
  backdrop-filter: blur(8px);
  z-index: 20;
}

.admin-app-dialog__panel {
  width: min(1120px, calc(100vw - 32px));
  max-height: calc(100vh - 32px);
  overflow: auto;
  display: grid;
  gap: 18px;
  padding: 24px;
  border: 1px solid var(--portal-color-border);
  border-radius: 24px;
  background: var(--portal-color-surface);
  box-shadow: 0 28px 90px rgba(10, 11, 13, 0.24);
}

.admin-app-dialog__header,
.admin-app-dialog__actions {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.admin-app-dialog__header h2,
.admin-app-dialog__header p,
.admin-app-dialog__section h3,
.admin-app-dialog__subsection h4 {
  margin: 0;
}

.admin-app-dialog__header p,
.admin-app-dialog__hint {
  color: var(--portal-color-body);
}

.admin-app-dialog__section,
.admin-app-dialog__details {
  display: grid;
  gap: 12px;
  padding: 16px;
  border: 1px solid var(--portal-color-border);
  border-radius: 18px;
  background: var(--portal-color-page);
}

.admin-app-dialog__details summary {
  font-weight: 700;
  cursor: pointer;
}

.admin-app-dialog__details-body {
  display: grid;
  gap: 14px;
  padding-top: 12px;
}

.admin-app-dialog__subsection {
  display: grid;
  gap: 10px;
  padding: 12px;
  border-radius: 16px;
  background: var(--portal-color-surface);
}

.admin-app-dialog__grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.admin-app-dialog__grid label {
  display: grid;
  gap: 6px;
}

.admin-app-dialog__wide {
  grid-column: 1 / -1;
}

.admin-app-dialog__checkbox {
  align-self: end;
  display: flex !important;
  align-items: center;
  gap: 8px !important;
}

.admin-app-dialog__warning {
  padding: 10px 12px;
  border-radius: 14px;
  background: #fff7ed;
  color: var(--portal-color-warning);
}

.admin-app-dialog__preview {
  padding: 10px 12px;
  border-radius: 14px;
  background: rgba(0, 82, 255, 0.08);
  color: var(--portal-color-primary);
}

input,
select,
button {
  border-radius: 14px;
}

input,
select {
  border: 1px solid transparent;
  padding: 10px 12px;
  background: var(--portal-color-surface-soft);
  color: var(--portal-color-ink);
}

input:focus,
select:focus {
  outline: none;
  border-color: rgba(0, 82, 255, 0.2);
  background: var(--portal-color-surface);
}

button {
  min-height: 42px;
  border: 1px solid var(--portal-color-border);
  background: var(--portal-color-surface);
  color: var(--portal-color-ink);
  padding: 0 16px;
  cursor: pointer;
  transition: border-color 0.2s ease, color 0.2s ease;
}

button:hover:not(:disabled) {
  border-color: var(--portal-color-primary);
  color: var(--portal-color-primary);
}

@media (max-width: 760px) {
  .admin-app-dialog__grid {
    grid-template-columns: 1fr;
  }
}
</style>
