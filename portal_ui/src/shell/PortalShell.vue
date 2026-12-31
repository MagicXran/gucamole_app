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
  grid-template-columns: 232px minmax(0, 1fr);
  background: var(--portal-bg);
}

.portal-shell__main {
  display: grid;
  grid-template-rows: auto auto minmax(0, 1fr);
  min-width: 0;
}

.portal-shell__content {
  padding: 20px 24px 28px;
  min-width: 0;
  container-type: inline-size;
}

@media (max-width: 900px) {
  .portal-shell {
    grid-template-columns: 1fr;
  }
}
</style>
