<template>
  <div class="portal-shell">
    <div
      v-if="mobileNavOpen"
      class="portal-shell__backdrop"
      aria-hidden="true"
      @click="closeMobileNav"
    />
    <PortalSidebar :class="{ 'sidebar--drawer-open': mobileNavOpen }" />
    <main class="portal-shell__main">
      <PortalTopbar />
      <PortalBreadcrumb />
      <section class="portal-shell__content">
        <RouterView />
      </section>
    </main>
    <OnboardingGuideModal />
    <QuickCommandPalette />
    <UiToastRegion />
  </div>
</template>

<script setup lang="ts">
import { onBeforeUnmount, onMounted, watch } from 'vue'
import { RouterView, useRoute } from 'vue-router'

import UiToastRegion from '@/components/ui/UiToastRegion.vue'
import { useSessionStore } from '@/stores/session'

import OnboardingGuideModal from './OnboardingGuideModal.vue'
import PortalBreadcrumb from './PortalBreadcrumb.vue'
import PortalSidebar from './PortalSidebar.vue'
import PortalTopbar from './PortalTopbar.vue'
import QuickCommandPalette from './QuickCommandPalette.vue'
import { useOnboardingGuide } from './useOnboardingGuide'
import { closeMobileNav, useShellChrome } from './useShellChrome'

const route = useRoute()
const sessionStore = useSessionStore()
const { maybeAutoOpen } = useOnboardingGuide()
const { mobileNavOpen } = useShellChrome()

watch(
  () => route.path,
  () => {
    closeMobileNav()
  },
)

function handleEscape(event: KeyboardEvent) {
  if (event.key === 'Escape' && mobileNavOpen.value) {
    closeMobileNav()
  }
}

onMounted(() => {
  window.addEventListener('keydown', handleEscape)
  if (sessionStore.authenticated) {
    maybeAutoOpen(route.path)
  }
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', handleEscape)
})
</script>

<style scoped>
.portal-shell {
  min-height: 100vh;
  display: grid;
  grid-template-columns: 232px minmax(0, 1fr);
  background: var(--portal-bg);
}

.portal-shell__backdrop {
  display: none;
}

.portal-shell__main {
  display: grid;
  grid-template-rows: auto auto minmax(0, 1fr);
  min-width: 0;
}

.portal-shell__content {
  padding: 18px 24px 28px;
  min-width: 0;
  container-type: inline-size;
}

@media (max-width: 960px) {
  .portal-shell {
    grid-template-columns: 1fr;
  }

  .portal-shell__backdrop {
    display: block;
    position: fixed;
    inset: 0;
    z-index: 35;
    background: rgba(15, 23, 42, 0.45);
    backdrop-filter: blur(2px);
  }

  .portal-shell__content {
    padding: 14px 16px 24px;
  }
}
</style>
