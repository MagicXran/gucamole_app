<template>
  <header class="topbar">
    <div class="topbar__left">
      <span class="topbar__title">南钢 · 仿真计算工作台</span>
    </div>

    <div class="topbar__actions">
      <button
        type="button"
        class="topbar__guide"
        data-testid="portal-open-guide"
        @click="openGuide(0)"
      >
        <svg class="topbar__guide-icon" viewBox="0 0 20 20" fill="none" aria-hidden="true">
          <circle cx="10" cy="10" r="7.2" stroke="currentColor" stroke-width="1.6" />
          <path d="M10 9.2v4.3M10 6.5h.01" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" />
        </svg>
        <span>使用引导</span>
        <span v-if="!hasSeen" class="topbar__guide-dot" aria-hidden="true" />
      </button>

      <div class="topbar__user">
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
import { useRouter } from 'vue-router'

import { useOnboardingGuide } from '@/shell/useOnboardingGuide'
import { useSessionStore } from '@/stores/session'

const router = useRouter()
const sessionStore = useSessionStore()
const { hasSeen, openGuide } = useOnboardingGuide()
const displayName = computed(() => sessionStore.user?.display_name || sessionStore.user?.username || '未登录')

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
}

.topbar__title {
  font-size: 14px;
  font-weight: 700;
  letter-spacing: 0.04em;
  color: var(--portal-ink);
}

.topbar__actions {
  display: flex;
  align-items: center;
  gap: 10px;
}

.topbar__guide {
  position: relative;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-height: 34px;
  padding: 0 12px;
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
  gap: 6px;
  min-height: 34px;
  padding: 0 12px;
  border-radius: var(--portal-radius-md);
  border: 1px solid var(--portal-border);
  background: var(--portal-surface-subtle);
  color: var(--portal-ink);
  font-size: 13px;
  font-weight: 600;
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
</style>
