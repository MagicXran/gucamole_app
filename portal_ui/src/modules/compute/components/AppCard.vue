<template>
  <article
    class="app-card"
    :class="[`app-card--${kindSlug}`, { 'app-card--pinned': pinned }]"
    role="button"
    tabindex="0"
    :aria-busy="launching ? 'true' : 'false'"
    @click="handleLaunch"
    @keydown.enter.prevent="handleLaunch"
  >
    <header class="app-card__header">
      <div class="app-card__identity">
        <span class="app-card__glyph" :class="`app-card__glyph--${kindSlug}`" aria-hidden="true">{{ appInitial }}</span>
        <div class="app-card__titles">
          <h2>{{ app.name }}</h2>
          <p>{{ kindLabel }} · {{ launchLabel }}</p>
        </div>
      </div>
      <div class="app-card__head-right">
        <button
          v-if="showPin"
          type="button"
          class="app-card__pin"
          :class="{ 'app-card__pin--active': pinned }"
          :aria-pressed="pinned ? 'true' : 'false'"
          :aria-label="pinned ? `取消收藏 ${app.name}` : `收藏 ${app.name}`"
          :title="pinned ? '取消置顶收藏' : '置顶到常用收藏'"
          :data-testid="`app-pin-${app.id}`"
          @click.stop="emit('toggle-pin', app.id)"
        >
          {{ pinned ? '★' : '☆' }}
        </button>
        <UiStatusBadge
          :class="['app-card__status', statusToneClass]"
          :label="app.resource_status_label || (app.has_capacity ? '可用' : '忙碌')"
          :tone="statusTone"
        />
      </div>
    </header>

    <div class="app-card__metrics ui-tabular">
      <div class="app-card__metric">
        <span>并发占用</span>
        <strong>{{ app.active_count }} / {{ app.max_concurrent }}</strong>
      </div>
      <div class="app-card__metric">
        <span>当前排队</span>
        <strong>{{ app.queued_count }}</strong>
      </div>
      <div class="app-card__metric">
        <span>接入协议</span>
        <strong>{{ app.protocol.toUpperCase() }}</strong>
      </div>
      <div class="app-card__meter" aria-hidden="true">
        <div
          class="app-card__meter-fill"
          :class="`app-card__meter-fill--${utilizationTone}`"
          :style="{ width: `${utilizationPct}%` }"
        />
      </div>
    </div>

    <div class="app-card__hint-row">
      <span class="app-card__hint">{{ fileHintShort }}</span>
    </div>

    <footer class="app-card__actions">
      <button
        type="button"
        class="ui-btn ui-btn--primary app-card__launch-btn"
        :disabled="launching"
        @click.stop="handleLaunch"
      >
        {{ launching ? '启动中...' : '启动应用' }}
      </button>
      <RouterLink
        v-if="detailPoolId"
        class="app-card__link"
        :to="`/compute/pools/${detailPoolId}`"
        @click.stop
      >
        详情与文档 →
      </RouterLink>
    </footer>

    <p v-if="errorMessage" class="app-card__error" role="alert">{{ errorMessage }}</p>
  </article>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { RouterLink } from 'vue-router'

import UiStatusBadge from '@/components/ui/UiStatusBadge.vue'
import { launchRemoteApp } from '@/modules/compute/services/launch'
import { notifySoftwareLaunchHint } from '@/shell/useOnboardingGuide'
import type { ComputeAppCard } from '@/types/compute'

const props = withDefaults(
  defineProps<{
    app: ComputeAppCard
    pinned?: boolean
    showPin?: boolean
  }>(),
  {
    pinned: false,
    showPin: false,
  },
)

const emit = defineEmits<{
  'toggle-pin': [appId: number]
}>()

const statusTone = computed<'success' | 'warning' | 'danger' | 'info' | 'neutral'>(() => {
  const raw = props.app.resource_status_tone
  if (raw === 'success' || raw === 'warning' || raw === 'danger' || raw === 'info') {
    return raw
  }
  return props.app.has_capacity ? 'success' : 'warning'
})

const statusToneClass = computed(() => `app-card__status--${props.app.resource_status_tone || 'neutral'}`)
const detailPoolId = computed(() => props.app.capacity_pool_id ?? props.app.pool_id ?? null)
const appInitial = computed(() => (props.app.name.trim()[0] || 'A').toUpperCase())
const kindSlug = computed(() => {
  if (props.app.app_kind === 'simulation_app') return 'simulation'
  if (props.app.app_kind === 'compute_tool') return 'tool'
  return 'commercial'
})
const kindLabel = computed(() => {
  if (props.app.app_kind === 'simulation_app') return '仿真 APP'
  if (props.app.app_kind === 'compute_tool') return '计算工具'
  return '商业软件'
})
const utilizationPct = computed(() => {
  const max = Math.max(1, Number(props.app.max_concurrent || 1))
  const active = Math.max(0, Number(props.app.active_count || 0))
  return Math.min(100, Math.round((active / max) * 100))
})
const utilizationTone = computed<'primary' | 'warning' | 'danger'>(() => {
  if (utilizationPct.value >= 95) return 'danger'
  if (utilizationPct.value >= 70) return 'warning'
  return 'primary'
})
const launchLabel = computed(() => {
  if (props.app.launch_target_kind === 'standalone_runtime') return '独立运行'
  return detailPoolId.value ? `资源池 #${detailPoolId.value}` : '共享资源池'
})
const fileHintShort = computed(() => {
  const lower = props.app.name.toLowerCase()
  if (lower.includes('fluent') || lower.includes('ansys')) {
    return '目录提示：自绘对话框请选 U: 盘或 \\\\tsclient\\UserSpace'
  }
  if (lower.includes('freecad')) {
    return '目录提示：打开/保存默认定位至 U:（用户空间）'
  }
  return '目录提示：此电脑 › Workspace 上的 UserSpace'
})

const launching = ref(false)
const errorMessage = ref('')

async function handleLaunch() {
  if (launching.value) {
    return
  }
  launching.value = true
  errorMessage.value = ''
  try {
    notifySoftwareLaunchHint(props.app.name)
    await launchRemoteApp(props.app.id, props.app.name, detailPoolId.value || 0)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '远程应用启动失败'
  } finally {
    launching.value = false
  }
}
</script>

<style scoped>
.app-card {
  position: relative;
  container-type: inline-size;
  display: grid;
  gap: 14px;
  padding: 18px;
  border: 1px solid var(--portal-border);
  border-top: 3px solid var(--portal-primary);
  border-radius: var(--portal-radius-lg);
  background: var(--portal-surface);
  box-shadow: var(--portal-shadow-xs);
  cursor: pointer;
  transition: border-color 0.16s ease, box-shadow 0.16s ease, transform 0.16s ease;
}

.app-card--simulation {
  border-top-color: #0e7490;
}

.app-card--tool {
  border-top-color: #475569;
}

.app-card--pinned {
  background: linear-gradient(180deg, rgba(23, 92, 211, 0.03) 0%, var(--portal-surface) 44%);
}

.app-card:hover {
  transform: translateY(-1px);
  border-color: var(--portal-primary-border);
  box-shadow: var(--portal-shadow-soft);
}

.app-card__head-right {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}

.app-card__pin {
  display: grid;
  place-items: center;
  width: 26px;
  height: 26px;
  padding: 0;
  border-radius: 6px;
  border: 1px solid transparent;
  background: transparent;
  color: var(--portal-muted);
  font-size: 15px;
  line-height: 1;
  cursor: pointer;
  transition: color 0.14s ease, background-color 0.14s ease, border-color 0.14s ease;
}

.app-card__pin:hover {
  background: var(--portal-surface-soft);
  color: var(--portal-warning);
}

.app-card__pin--active {
  border-color: var(--portal-warning-border);
  background: var(--portal-warning-surface);
  color: var(--portal-warning);
}

.app-card__glyph--simulation {
  border-color: rgba(14, 116, 144, 0.3);
  background: rgba(14, 116, 144, 0.09);
  color: #0e7490;
}

.app-card__glyph--tool {
  border-color: var(--portal-border-strong);
  background: var(--portal-surface-soft);
  color: var(--portal-body);
}

.app-card__meter {
  grid-column: 1 / -1;
  height: 4px;
  margin-top: 2px;
  border-radius: 999px;
  background: var(--portal-surface-soft);
  overflow: hidden;
}

.app-card__meter-fill {
  height: 100%;
  border-radius: 999px;
  transition: width 0.24s ease;
}

.app-card__meter-fill--primary {
  background: var(--portal-primary);
}

.app-card__meter-fill--warning {
  background: var(--portal-warning);
}

.app-card__meter-fill--danger {
  background: var(--portal-danger);
}

.app-card__header {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
}

.app-card__identity {
  display: flex;
  align-items: center;
  gap: 11px;
  min-width: 0;
}

.app-card__glyph {
  display: grid;
  place-items: center;
  width: 38px;
  height: 38px;
  border-radius: var(--portal-radius-md);
  border: 1px solid var(--portal-primary-border);
  background: var(--portal-primary-soft);
  color: var(--portal-primary);
  font-size: 16px;
  font-weight: 800;
  flex-shrink: 0;
}

.app-card__titles {
  min-width: 0;
}

h2 {
  margin: 0;
  font-size: 16px;
  font-weight: 700;
  color: var(--portal-ink);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

p {
  margin: 3px 0 0;
  font-size: 12px;
  color: var(--portal-muted);
}

.app-card__metrics {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
  padding: 10px 12px;
  border-radius: var(--portal-radius-md);
  background: var(--portal-surface-subtle);
  border: 1px solid var(--portal-border);
}

.app-card__metric {
  display: grid;
  gap: 2px;
}

.app-card__metric span {
  font-size: 11px;
  color: var(--portal-muted);
}

.app-card__metric strong {
  font-size: 13px;
  font-weight: 700;
  color: var(--portal-ink);
}

.app-card__hint-row {
  padding: 7px 10px;
  border-radius: var(--portal-radius-sm);
  background: var(--portal-surface-soft);
}

.app-card__hint {
  display: block;
  font-size: 12px;
  color: var(--portal-body);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.app-card__actions {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.app-card__launch-btn {
  min-height: 34px;
  padding: 0 14px;
}

.app-card__link {
  color: var(--portal-primary);
  text-decoration: none;
  font-size: 13px;
  font-weight: 600;
}

.app-card__link:hover {
  text-decoration: underline;
}

.app-card__error {
  margin: 0;
  padding: 8px 10px;
  border-radius: var(--portal-radius-sm);
  background: var(--portal-danger-surface);
  color: var(--portal-danger);
  font-size: 12px;
}
</style>
