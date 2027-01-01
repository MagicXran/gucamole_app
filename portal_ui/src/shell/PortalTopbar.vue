<template>
  <header class="topbar">
    <div class="topbar__left">
      <button
        type="button"
        class="topbar__menu-btn"
        :aria-expanded="mobileNavOpen ? 'true' : 'false'"
        aria-label="切换侧边导航栏"
        data-testid="topbar-mobile-menu"
        @click="toggleMobileNav"
      >
        <svg viewBox="0 0 20 20" fill="none" aria-hidden="true">
          <path d="M3.5 5.5h13M3.5 10h13M3.5 14.5h13" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" />
        </svg>
      </button>
      <span class="topbar__title">南钢 · 仿真计算工作台</span>
    </div>

    <div class="topbar__actions">
      <button
        type="button"
        class="topbar__command"
        data-testid="topbar-open-command"
        @click="openCommandPalette"
      >
        <svg class="topbar__command-icon" viewBox="0 0 20 20" fill="none" aria-hidden="true">
          <circle cx="9" cy="9" r="5.5" stroke="currentColor" stroke-width="1.6" />
          <path d="m13.3 13.3 3.2 3.2" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" />
        </svg>
        <span class="topbar__command-text">搜索软件 / 跳转</span>
        <kbd class="topbar__kbd">Ctrl K</kbd>
      </button>

      <button
        type="button"
        class="topbar__guide"
        data-testid="portal-open-guide"
        @click="handleOpenGuide"
      >
        <svg class="topbar__guide-icon" viewBox="0 0 20 20" fill="none" aria-hidden="true">
          <circle cx="10" cy="10" r="7.2" stroke="currentColor" stroke-width="1.6" />
          <path d="M10 9.2v4.3M10 6.5h.01" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" />
        </svg>
        <span>使用引导</span>
        <span v-if="!hasSeen" class="topbar__guide-dot" aria-hidden="true" />
      </button>

      <div class="topbar__user">
        <span class="topbar__avatar" aria-hidden="true">{{ userInitial }}</span>
        <span class="topbar__user-name">{{ displayName }}</span>
        <span v-if="sessionStore.user?.is_admin" class="topbar__user-role">管理员</span>
      </div>

      <button
        class="ui-btn topbar__logout"
        type="button"
        data-testid="portal-logout"
        @click="logout"
      >
        退出
      </button>
    </div>
  </header>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { useOnboardingGuide } from '@/shell/useOnboardingGuide'
import { openCommandPalette, toggleMobileNav, useShellChrome } from '@/shell/useShellChrome'
import { useSessionStore } from '@/stores/session'

const router = useRouter()
const route = useRoute()
const sessionStore = useSessionStore()
const { hasSeen, openGuideForContext } = useOnboardingGuide()
const { mobileNavOpen } = useShellChrome()

const displayName = computed(() => sessionStore.user?.display_name || sessionStore.user?.username || '未登录')
const userInitial = computed(() => (displayName.value.trim()[0] || 'U').toUpperCase())

function handleOpenGuide() {
  openGuideForContext(route?.path || '/')
}

async function logout() {
  sessionStore.clearSession()
  if (router) {
    await router.replace('/login')
  }
}
</script>

<style scoped>
.topbar {
  position: sticky;
  top: 0;
  z-index: 20;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  min-height: 56px;
  padding: 0 24px;
  background: rgba(255, 255, 255, 0.94);
  color: var(--portal-ink);
  border-bottom: 1px solid var(--portal-border);
  backdrop-filter: blur(8px);
}

.topbar__left {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}

.topbar__menu-btn {
  display: none;
  place-items: center;
  width: 34px;
  height: 34px;
  padding: 0;
  border: 1px solid var(--portal-border);
  border-radius: var(--portal-radius-md);
  background: var(--portal-surface-subtle);
  color: var(--portal-ink);
  cursor: pointer;
}

.topbar__menu-btn svg {
  width: 18px;
  height: 18px;
}

.topbar__title {
  font-size: 14px;
  font-weight: 700;
  letter-spacing: 0.04em;
  color: var(--portal-ink);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.topbar__actions {
  display: flex;
  align-items: center;
  gap: 9px;
}

.topbar__command {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  min-height: 34px;
  padding: 0 10px;
  border: 1px solid var(--portal-border);
  border-radius: var(--portal-radius-md);
  background: var(--portal-surface-subtle);
  color: var(--portal-muted);
  font-size: 12.5px;
  font-weight: 500;
  cursor: pointer;
  transition: border-color 0.16s ease, color 0.16s ease, background-color 0.16s ease;
}

.topbar__command:hover {
  border-color: var(--portal-primary-border);
  background: var(--portal-surface);
  color: var(--portal-ink);
}

.topbar__command-icon {
  width: 14px;
  height: 14px;
}

.topbar__kbd {
  padding: 1px 5px;
  border-radius: 4px;
  border: 1px solid var(--portal-border);
  background: var(--portal-surface);
  color: var(--portal-muted);
  font-size: 11px;
  font-weight: 600;
}

.topbar__guide {
  position: relative;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-height: 34px;
  padding: 0 11px;
  border: 1px solid var(--portal-border);
  border-radius: var(--portal-radius-md);
  background: var(--portal-surface-subtle);
  color: var(--portal-body);
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
  transition: border-color 0.16s ease, color 0.16s ease, background-color 0.16s ease;
}

.topbar__guide:hover {
  border-color: var(--portal-primary-border);
  background: var(--portal-primary-soft);
  color: var(--portal-primary);
}

.topbar__guide-icon {
  width: 15px;
  height: 15px;
}

.topbar__guide-dot {
  width: 7px;
  height: 7px;
  border-radius: 999px;
  background: var(--portal-primary);
}

.topbar__user {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  min-height: 34px;
  padding: 0 10px 0 6px;
  border-radius: var(--portal-radius-md);
  border: 1px solid var(--portal-border);
  background: var(--portal-surface-subtle);
  color: var(--portal-ink);
  font-size: 13px;
  font-weight: 600;
}

.topbar__avatar {
  display: grid;
  place-items: center;
  width: 22px;
  height: 22px;
  border-radius: 6px;
  background: var(--portal-primary-soft);
  border: 1px solid var(--portal-primary-border);
  color: var(--portal-primary-strong);
  font-size: 11px;
  font-weight: 800;
}

.topbar__user-role {
  padding: 1px 6px;
  border-radius: 4px;
  background: var(--portal-primary-soft);
  color: var(--portal-primary);
  font-size: 11px;
  font-weight: 700;
}

.topbar__logout {
  min-height: 34px;
  padding: 0 12px;
}

@media (max-width: 960px) {
  .topbar {
    padding: 0 14px;
  }

  .topbar__menu-btn {
    display: grid;
  }

  .topbar__command-text,
  .topbar__kbd {
    display: none;
  }
}
</style>
