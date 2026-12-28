<template>
  <div class="portal-shell">
    <PortalSidebar />
    <main class="portal-shell__main">
      <PortalTopbar />
      <PortalBreadcrumb />
      <section class="portal-shell__content">
        <RouterView />
      </section>
    </main>
    <OnboardingGuideModal />
  </div>
</template>

<script setup lang="ts">
import { onMounted } from 'vue'
import { RouterView, useRoute } from 'vue-router'

import OnboardingGuideModal from './OnboardingGuideModal.vue'
import PortalBreadcrumb from './PortalBreadcrumb.vue'
import PortalSidebar from './PortalSidebar.vue'
import PortalTopbar from './PortalTopbar.vue'
import { useOnboardingGuide } from './useOnboardingGuide'
import { useSessionStore } from '@/stores/session'

const route = useRoute()
const sessionStore = useSessionStore()
const { maybeAutoOpen } = useOnboardingGuide()

onMounted(() => {
  if (sessionStore.authenticated) {
    maybeAutoOpen(route.path)
  }
})
</script>

<style scoped>
.portal-shell {
  min-height: 100vh;
  display: grid;
  grid-template-columns: 248px 1fr;
  background: var(--portal-color-page);
}

.portal-shell__main {
  display: grid;
  grid-template-rows: auto auto 1fr;
}

.portal-shell__content {
  padding: 28px;
}
</style>
