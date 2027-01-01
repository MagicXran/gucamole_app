<template>
  <dialog
    ref="dialogRef"
    class="cmd-palette"
    aria-label="全局快速跳转与软件启动"
    data-testid="quick-command-palette"
    @cancel.prevent="handleClose"
    @click="handleBackdropClick"
  >
    <div v-if="paletteOpen" class="cmd-palette__panel">
      <div class="cmd-palette__search">
        <svg class="cmd-palette__icon" viewBox="0 0 20 20" fill="none" aria-hidden="true">
          <circle cx="9" cy="9" r="5.8" stroke="currentColor" stroke-width="1.6" />
          <path d="m13.6 13.6 3.2 3.2" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" />
        </svg>
        <input
          ref="inputRef"
          v-model="query"
          type="search"
          class="cmd-palette__input"
          placeholder="搜索仿真软件、页面导航或快捷操作..."
          aria-label="搜索仿真软件、页面导航或快捷操作"
          data-testid="command-palette-input"
          @keydown="handleInputKeydown"
        />
        <kbd class="cmd-palette__kbd">Esc</kbd>
      </div>

      <div class="cmd-palette__body" role="listbox" aria-label="匹配结果">
        <p v-if="filteredItems.length === 0" class="cmd-palette__empty">
          未找到与「{{ query }}」匹配的软件、页面或操作
        </p>

        <button
          v-for="(item, idx) in filteredItems"
          :key="item.id"
          type="button"
          role="option"
          :aria-selected="idx === activeIndex ? 'true' : 'false'"
          class="cmd-palette__item"
          :class="{ 'cmd-palette__item--active': idx === activeIndex }"
          :data-testid="`command-item-${item.id}`"
          @mouseenter="activeIndex = idx"
          @click="executeItem(item)"
        >
          <div class="cmd-palette__item-main">
            <span class="cmd-palette__group-badge">{{ item.group }}</span>
            <span class="cmd-palette__item-title">{{ item.title }}</span>
            <span v-if="item.subtitle" class="cmd-palette__item-sub">{{ item.subtitle }}</span>
          </div>
          <span v-if="item.meta" class="cmd-palette__item-meta ui-tabular">{{ item.meta }}</span>
        </button>
      </div>

      <footer class="cmd-palette__footer">
        <span><kbd>↑</kbd><kbd>↓</kbd> 选择</span>
        <span><kbd>Enter</kbd> 执行</span>
        <span><kbd>Ctrl</kbd>+<kbd>K</kbd> 随时唤起</span>
      </footer>
    </div>
  </dialog>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { pushToast } from '@/composables/useToast'
import { launchRemoteApp } from '@/modules/compute/services/launch'
import {
  copyRemoteUserSpaceUnc,
  notifySoftwareLaunchHint,
  useOnboardingGuide,
} from '@/shell/useOnboardingGuide'
import { closeCommandPalette, toggleCommandPalette, useShellChrome } from '@/shell/useShellChrome'
import { useComputeStore } from '@/stores/compute'
import { useNavigationStore } from '@/stores/navigation'

interface CommandEntry {
  id: string
  group: '启动软件' | '导航页面' | '快捷操作'
  title: string
  subtitle?: string
  meta?: string
  keywords: string
  run: () => void | Promise<void>
}

const route = useRoute()
const router = useRouter()
const computeStore = useComputeStore()
const navigationStore = useNavigationStore()
const { openGuideForContext } = useOnboardingGuide()
const { paletteOpen } = useShellChrome()

const dialogRef = ref<HTMLDialogElement | null>(null)
const inputRef = ref<HTMLInputElement | null>(null)
const query = ref('')
const activeIndex = ref(0)

const allItems = computed<CommandEntry[]>(() => {
  const entries: CommandEntry[] = []

  for (const app of computeStore.apps) {
    const poolId = app.capacity_pool_id ?? app.pool_id ?? 0
    entries.push({
      id: `app-${app.id}`,
      group: '启动软件',
      title: app.name,
      subtitle: app.protocol ? `${app.protocol.toUpperCase()} RemoteApp` : 'RemoteApp',
      meta: `${app.active_count}/${app.max_concurrent}`,
      keywords: `${app.name} ${app.app_kind || ''} ${app.protocol || ''} 启动 运行`.toLowerCase(),
      run: async () => {
        notifySoftwareLaunchHint(app.name)
        await launchRemoteApp(app.id, app.name, poolId)
      },
    })
  }

  for (const group of navigationStore.menuTree) {
    for (const child of group.children || []) {
      if (!child.path) continue
      entries.push({
        id: `nav-${child.key}`,
        group: '导航页面',
        title: child.title,
        subtitle: group.title,
        meta: child.path,
        keywords: `${child.title} ${group.title} ${child.path}`.toLowerCase(),
        run: async () => {
          await router.push(child.path!)
        },
      })
    }
  }

  entries.push(
    {
      id: 'action-copy-unc',
      group: '快捷操作',
      title: '复制共享盘路径 \\\\tsclient\\UserSpace',
      subtitle: '适用于 Fluent / FreeCAD 等自绘文件对话框地址栏',
      keywords: 'copy unc tsclient userspace 共享盘 路径 复制'.toLowerCase(),
      run: async () => {
        const ok = await copyRemoteUserSpaceUnc()
        pushToast({
          title: ok ? '已复制共享盘路径' : '复制失败，请手动复制',
          detail: '\\\\tsclient\\UserSpace',
          tone: ok ? 'success' : 'warning',
        })
      },
    },
    {
      id: 'action-new-booking',
      group: '快捷操作',
      title: '前往资源预约并登记时段',
      subtitle: '打开日 / 周 / 月预约排班日历',
      keywords: 'booking 预约 排班 日历 登记'.toLowerCase(),
      run: async () => {
        await router.push('/my/bookings')
      },
    },
    {
      id: 'action-open-guide',
      group: '快捷操作',
      title: '打开智能使用引导',
      subtitle: '自动定位当前页面对应的操作章节',
      keywords: 'guide help 引导 帮助 上手'.toLowerCase(),
      run: () => {
        openGuideForContext(route.path)
      },
    },
  )

  return entries
})

const filteredItems = computed(() => {
  const kw = query.value.trim().toLowerCase()
  if (!kw) return allItems.value.slice(0, 12)
  const terms = kw.split(/\s+/).filter(Boolean)
  return allItems.value
    .filter((entry) => terms.every((term) => entry.keywords.includes(term)))
    .slice(0, 14)
})

watch(filteredItems, () => {
  activeIndex.value = 0
})

function syncDialog(open: boolean) {
  const el = dialogRef.value
  if (!el) return
  if (open) {
    query.value = ''
    activeIndex.value = 0
    if (computeStore.apps.length === 0 && !computeStore.loading) {
      void computeStore.loadApps()
    }
    if (!el.open) {
      if (typeof el.showModal === 'function') {
        el.showModal()
      } else {
        el.setAttribute('open', '')
      }
    }
    void nextTick(() => {
      inputRef.value?.focus()
    })
  } else if (el.open) {
    if (typeof el.close === 'function') {
      el.close()
    } else {
      el.removeAttribute('open')
    }
  }
}

watch(paletteOpen, (open) => {
  syncDialog(open)
})

function handleClose() {
  closeCommandPalette()
}

function handleBackdropClick(event: MouseEvent) {
  if (event.target === dialogRef.value) {
    handleClose()
  }
}

function handleInputKeydown(event: KeyboardEvent) {
  const count = filteredItems.value.length
  if (event.key === 'ArrowDown' && count > 0) {
    event.preventDefault()
    activeIndex.value = (activeIndex.value + 1) % count
    return
  }
  if (event.key === 'ArrowUp' && count > 0) {
    event.preventDefault()
    activeIndex.value = (activeIndex.value - 1 + count) % count
    return
  }
  if (event.key === 'Enter' && count > 0) {
    event.preventDefault()
    // Modern Web Guidance: IME-safe Enter guard (incl. Safari keyCode 229 fallback)
    if (event.isComposing || event.keyCode === 229) {
      return
    }
    const target = filteredItems.value[activeIndex.value]
    if (target) {
      void executeItem(target)
    }
  }
}

async function executeItem(item: CommandEntry) {
  closeCommandPalette()
  try {
    await item.run()
  } catch (error) {
    pushToast({
      title: '快捷执行失败',
      detail: error instanceof Error ? error.message : '请稍后重试',
      tone: 'danger',
    })
  }
}

function handleGlobalShortcut(event: KeyboardEvent) {
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
    event.preventDefault()
    toggleCommandPalette()
  }
}

onMounted(() => {
  window.addEventListener('keydown', handleGlobalShortcut)
  if (paletteOpen.value) {
    syncDialog(true)
  }
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', handleGlobalShortcut)
})
</script>

<style scoped>
.cmd-palette {
  width: min(620px, calc(100vw - 32px));
  margin: 10vh auto auto;
  padding: 0;
  border: 1px solid var(--portal-border-strong);
  border-radius: var(--portal-radius-xl);
  background: var(--portal-surface);
  color: var(--portal-ink);
  box-shadow: var(--portal-shadow-dialog);
  overflow: hidden;
}

.cmd-palette__panel {
  display: grid;
  grid-template-rows: auto minmax(0, 1fr) auto;
  max-height: min(520px, 74vh);
}

.cmd-palette__search {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 12px 16px;
  border-bottom: 1px solid var(--portal-border);
  background: var(--portal-surface);
}

.cmd-palette__icon {
  width: 18px;
  height: 18px;
  color: var(--portal-muted);
  flex-shrink: 0;
}

.cmd-palette__input {
  flex: 1;
  min-width: 0;
  border: none;
  outline: none;
  background: transparent;
  color: var(--portal-ink);
  font-size: 14px;
}

.cmd-palette__input:focus-visible {
  outline: none;
}

.cmd-palette__kbd {
  padding: 2px 6px;
  border: 1px solid var(--portal-border);
  border-radius: 5px;
  background: var(--portal-surface-subtle);
  color: var(--portal-muted);
  font-size: 11px;
  font-weight: 600;
}

.cmd-palette__body {
  overflow-y: auto;
  padding: 8px;
  display: grid;
  gap: 4px;
}

.cmd-palette__empty {
  margin: 0;
  padding: 28px 16px;
  text-align: center;
  color: var(--portal-muted);
  font-size: 13px;
}

.cmd-palette__item {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 12px;
  border: 1px solid transparent;
  border-radius: var(--portal-radius-md);
  background: transparent;
  color: var(--portal-ink);
  text-align: left;
  cursor: pointer;
}

.cmd-palette__item--active {
  border-color: var(--portal-primary-border);
  background: var(--portal-primary-soft);
}

.cmd-palette__item-main {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  flex-wrap: wrap;
}

.cmd-palette__group-badge {
  padding: 1px 6px;
  border-radius: 4px;
  border: 1px solid var(--portal-border);
  background: var(--portal-surface-subtle);
  color: var(--portal-muted);
  font-size: 11px;
  font-weight: 700;
}

.cmd-palette__item-title {
  font-size: 13.5px;
  font-weight: 600;
  color: var(--portal-ink);
}

.cmd-palette__item-sub {
  font-size: 12px;
  color: var(--portal-muted);
}

.cmd-palette__item-meta {
  font-size: 12px;
  color: var(--portal-muted);
  flex-shrink: 0;
}

.cmd-palette__footer {
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
  padding: 9px 16px;
  border-top: 1px solid var(--portal-border);
  background: var(--portal-surface-subtle);
  color: var(--portal-muted);
  font-size: 11.5px;
}

.cmd-palette__footer kbd {
  padding: 1px 5px;
  margin-right: 3px;
  border: 1px solid var(--portal-border);
  border-radius: 4px;
  background: var(--portal-surface);
  font-size: 11px;
}
</style>
