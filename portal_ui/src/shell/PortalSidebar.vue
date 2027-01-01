<template>
  <aside class="sidebar" aria-label="主导航">
    <div class="sidebar__brand">
      <div class="sidebar__brand-main">
        <div class="sidebar__logo" aria-hidden="true">NG</div>
        <div class="sidebar__brand-copy">
          <div class="sidebar__brand-title">南京钢铁</div>
          <div class="sidebar__brand-subtitle">SIMULATION PORTAL</div>
        </div>
      </div>
      <button
        type="button"
        class="sidebar__drawer-close"
        aria-label="收起导航菜单"
        @click="closeMobileNav"
      >
        ×
      </button>
    </div>

    <nav class="sidebar__nav">
      <section v-for="group in menuTree" :key="group.key" class="sidebar__group">
        <RouterLink
          v-if="group.path"
          :to="group.path"
          class="sidebar__group-link"
          active-class="sidebar__group-link--active"
        >
          <span class="sidebar__dot" aria-hidden="true" />
          <span>{{ group.title }}</span>
        </RouterLink>
        <div v-else class="sidebar__group-title">{{ group.title }}</div>

        <RouterLink
          v-for="child in group.children || []"
          :key="child.key"
          :to="child.path || '/'"
          class="sidebar__item"
          active-class="sidebar__item--active"
          @click="closeMobileNav"
        >
          <svg class="sidebar__icon" viewBox="0 0 20 20" fill="none" aria-hidden="true">
            <template v-if="iconKind(child.key) === 'compute'">
              <rect x="3" y="4" width="14" height="10" rx="2" stroke="currentColor" stroke-width="1.6" />
              <path d="M7 17h6M10 14v3" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" />
            </template>
            <template v-else-if="iconKind(child.key) === 'workspace'">
              <path d="M3 6a1.5 1.5 0 0 1 1.5-1.5h3.7l1.6 1.8h5.7A1.5 1.5 0 0 1 17 7.8v6.7A1.5 1.5 0 0 1 15.5 16h-11A1.5 1.5 0 0 1 3 14.5V6Z" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round" />
            </template>
            <template v-else-if="iconKind(child.key) === 'bookings'">
              <rect x="3" y="4.5" width="14" height="12.5" rx="2" stroke="currentColor" stroke-width="1.6" />
              <path d="M6.5 2.8v3M13.5 2.8v3M3 8.5h14" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" />
            </template>
            <template v-else-if="iconKind(child.key) === 'cases'">
              <path d="M5 3.5h7.5L16 7v9.5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1v-12a1 1 0 0 1 1-1Z" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round" />
              <path d="M7 10.5h6M7 13.5h4" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" />
            </template>
            <template v-else-if="iconKind(child.key) === 'apps'">
              <rect x="3" y="3" width="6" height="6" rx="1.4" stroke="currentColor" stroke-width="1.6" />
              <rect x="11" y="3" width="6" height="6" rx="1.4" stroke="currentColor" stroke-width="1.6" />
              <rect x="3" y="11" width="6" height="6" rx="1.4" stroke="currentColor" stroke-width="1.6" />
              <path d="M14 11v6M11 14h6" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" />
            </template>
            <template v-else-if="iconKind(child.key) === 'sdk'">
              <path d="m7 6-4 4 4 4M13 6l4 4-4 4M11 4 9 16" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" />
            </template>
            <template v-else-if="iconKind(child.key) === 'resources'">
              <path d="M10 3 17 6.8 10 10.6 3 6.8 10 3ZM3 10.8l7 3.7 7-3.7" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round" stroke-linecap="round" />
            </template>
            <template v-else-if="iconKind(child.key) === 'operations'">
              <path d="M3 10.5h3.2l1.8-4.5 3.2 8 2-3.5H17" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" />
            </template>
            <template v-else-if="iconKind(child.key) === 'access'">
              <circle cx="8" cy="7" r="2.8" stroke="currentColor" stroke-width="1.6" />
              <path d="M3.5 16c.6-2.5 2.4-3.8 4.5-3.8s3.9 1.3 4.5 3.8M13.5 8.5h3.5M15.2 6.8v3.4" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" />
            </template>
            <template v-else>
              <path d="M4 15.5V9.5M8.5 15.5V5.5M13 15.5V11M16.5 15.5V7.5" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" />
            </template>
          </svg>
          <span>{{ child.title }}</span>
        </RouterLink>
      </section>
    </nav>

    <footer class="sidebar__footer">
      <span class="sidebar__env-tag">通用仿真云 · v2</span>
    </footer>
  </aside>
</template>

<script setup lang="ts">
import { storeToRefs } from 'pinia'
import { RouterLink } from 'vue-router'

import { closeMobileNav } from '@/shell/useShellChrome'
import { useNavigationStore } from '@/stores/navigation'

const navigationStore = useNavigationStore()
const { menuTree } = storeToRefs(navigationStore)

function iconKind(key: string): string {
  if (key.includes('compute')) return 'compute'
  if (key.includes('simulation-apps')) return 'apps'
  if (key.includes('sdk')) return 'sdk'
  if (key.includes('workspace')) return 'workspace'
  if (key.includes('booking')) return 'bookings'
  if (key.includes('case')) return 'cases'
  if (key.includes('resource') || key.includes('pool') || key.includes('app')) return 'resources'
  if (key.includes('operation') || key.includes('monitor') || key.includes('queue') || key.includes('worker')) return 'operations'
  if (key.includes('access') || key.includes('user') || key.includes('acl')) return 'access'
  return 'insights'
}
</script>

<style scoped>
.sidebar {
  display: flex;
  flex-direction: column;
  padding: 16px 12px;
  background: var(--portal-sidebar-bg);
  color: var(--portal-sidebar-ink);
  border-right: 1px solid rgba(255, 255, 255, 0.08);
}

.sidebar__brand {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 6px 10px 16px;
  margin-bottom: 12px;
  border-bottom: 1px solid rgba(255, 255, 255, 0.08);
}

.sidebar__brand-main {
  display: flex;
  align-items: center;
  gap: 10px;
}

.sidebar__drawer-close {
  display: none;
  place-items: center;
  width: 28px;
  height: 28px;
  border: 1px solid rgba(255, 255, 255, 0.14);
  border-radius: var(--portal-radius-sm);
  background: transparent;
  color: #cbd5e1;
  font-size: 18px;
  line-height: 1;
  cursor: pointer;
}

.sidebar__logo {
  width: 34px;
  height: 34px;
  border-radius: var(--portal-radius-md);
  display: grid;
  place-items: center;
  background: var(--portal-primary);
  color: #ffffff;
  font-size: 13px;
  font-weight: 800;
  letter-spacing: 0.04em;
  flex-shrink: 0;
}

.sidebar__brand-title {
  color: #f8fafc;
  font-size: 15px;
  font-weight: 700;
  letter-spacing: 0.04em;
  line-height: 1.2;
}

.sidebar__brand-subtitle {
  margin-top: 2px;
  font-size: 10px;
  letter-spacing: 0.1em;
  color: #94a3b8;
}

.sidebar__nav {
  flex: 1;
  display: grid;
  align-content: start;
  gap: 14px;
}

.sidebar__group {
  display: grid;
  gap: 3px;
}

.sidebar__group + .sidebar__group {
  padding-top: 12px;
  border-top: 1px solid rgba(255, 255, 255, 0.07);
}

.sidebar__group-title {
  padding: 4px 10px 6px;
  color: #94a3b8;
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}

.sidebar__group-link,
.sidebar__item {
  position: relative;
  display: flex;
  align-items: center;
  gap: 10px;
  min-height: 38px;
  padding: 0 11px;
  border-radius: var(--portal-radius-md);
  color: var(--portal-sidebar-ink);
  font-size: 13.5px;
  font-weight: 500;
  text-decoration: none;
  transition: background-color 0.15s ease, color 0.15s ease;
}

.sidebar__group-link:hover,
.sidebar__item:hover {
  background: var(--portal-sidebar-hover);
  color: #f8fafc;
}

.sidebar__group-link--active,
.sidebar__item--active {
  background: var(--portal-sidebar-active);
  color: #ffffff;
  font-weight: 600;
}

.sidebar__item--active::before,
.sidebar__group-link--active::before {
  content: '';
  position: absolute;
  inset: 7px auto 7px 0;
  width: 3px;
  border-radius: 0 3px 3px 0;
  background: #60a5fa;
}

.sidebar__icon {
  width: 17px;
  height: 17px;
  flex-shrink: 0;
  opacity: 0.86;
}

.sidebar__item--active .sidebar__icon {
  opacity: 1;
  color: #93c5fd;
}

.sidebar__dot {
  width: 6px;
  height: 6px;
  border-radius: 999px;
  background: currentColor;
}

.sidebar__footer {
  padding: 12px 10px 4px;
  border-top: 1px solid rgba(255, 255, 255, 0.07);
}

.sidebar__env-tag {
  font-size: 11px;
  color: #64748b;
  letter-spacing: 0.03em;
}

@media (max-width: 960px) {
  .sidebar {
    position: fixed;
    inset: 0 auto 0 0;
    width: 248px;
    z-index: 40;
    transform: translateX(-105%);
    transition: transform 0.2s ease;
    box-shadow: 0 18px 42px rgba(15, 23, 42, 0.36);
  }

  .sidebar.sidebar--drawer-open {
    transform: translateX(0);
  }

  .sidebar__drawer-close {
    display: grid;
  }
}

@media (prefers-reduced-motion: reduce) {
  .sidebar {
    transition: none;
  }
}
</style>
