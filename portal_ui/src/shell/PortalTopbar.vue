<template>
  <header class="topbar">
    <div class="topbar__title">南钢-仿真</div>
    <div class="topbar__actions">
      <button
        type="button"
        class="topbar__guide"
        data-testid="portal-open-guide"
        @click="openGuide(0)"
      >
        <svg class="topbar__guide-icon" viewBox="0 0 20 20" fill="none" aria-hidden="true">
          <circle cx="10" cy="10" r="7.2" stroke="currentColor" stroke-width="1.6" />
          <path d="m12.8 7.2-1.8 4.2-3.8 1.4 1.8-4.2 3.8-1.4Z" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round" />
        </svg>
        <span>使用引导</span>
        <span v-if="!hasSeen" class="topbar__guide-dot" aria-hidden="true" />
      </button>
      <a class="topbar__link" href="/portal/my/workspace">结果中心</a>
      <div class="topbar__user">{{ displayName }}</div>
      <button class="topbar__logout" type="button" data-testid="portal-logout" @click="logout">退出</button>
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
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 16px 24px;
  background: rgba(255, 255, 255, 0.9);
  color: var(--portal-color-ink);
  border-bottom: 1px solid var(--portal-color-border);
  backdrop-filter: blur(10px);
}

.topbar__title {
  font-weight: 700;
  letter-spacing: 0.08em;
}

.topbar__actions {
  display: flex;
  align-items: center;
  gap: 16px;
}

.topbar__guide {
  position: relative;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-height: 36px;
  padding: 0 13px;
  border: 1px solid rgba(0, 82, 255, 0.22);
  border-radius: 999px;
  background: rgba(0, 82, 255, 0.06);
  color: var(--portal-color-primary);
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
  transition: background 0.18s ease, border-color 0.18s ease, color 0.18s ease;
}

.topbar__guide:hover {
  background: var(--portal-color-primary);
  border-color: var(--portal-color-primary);
  color: #fff;
}

.topbar__guide-icon {
  width: 15px;
  height: 15px;
}

.topbar__guide-dot {
  position: absolute;
  top: 4px;
  right: 5px;
  width: 7px;
  height: 7px;
  border-radius: 999px;
  background: #ff4d4f;
  box-shadow: 0 0 0 2px #fff;
}

.topbar__link {
  color: var(--portal-color-body);
  text-decoration: none;
  font-weight: 500;
}

.topbar__link:hover {
  color: var(--portal-color-primary);
}

.topbar__user {
  padding: 8px 14px;
  border-radius: 999px;
  background: var(--portal-color-surface-soft);
  color: var(--portal-color-ink);
  font-size: 14px;
}

.topbar__logout {
  min-height: 40px;
  padding: 0 16px;
  border: 1px solid var(--portal-color-border);
  border-radius: 999px;
  background: var(--portal-color-surface);
  color: var(--portal-color-ink);
  cursor: pointer;
  transition: border-color 0.2s ease, color 0.2s ease;
}

.topbar__logout:hover {
  border-color: var(--portal-color-primary);
  color: var(--portal-color-primary);
}
</style>
