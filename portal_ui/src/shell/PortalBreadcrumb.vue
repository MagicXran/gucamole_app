<template>
  <nav class="breadcrumb" aria-label="页面路径">
    <template v-for="(item, index) in breadcrumb" :key="item">
      <span
        class="breadcrumb__item"
        :class="{ 'breadcrumb__item--current': index === breadcrumb.length - 1 }"
      >
        {{ item }}
      </span>
      <span v-if="index < breadcrumb.length - 1" class="breadcrumb__sep" aria-hidden="true">/</span>
    </template>
  </nav>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useRoute } from 'vue-router'

import { useNavigationStore } from '@/stores/navigation'

const route = useRoute()
const navigationStore = useNavigationStore()
const breadcrumb = computed(() => {
  const raw = navigationStore.resolveBreadcrumb(route.path)
  return raw.filter((label, idx) => idx === 0 || label !== raw[idx - 1])
})
</script>

<style scoped>
.breadcrumb {
  display: flex;
  align-items: center;
  padding: 10px 24px;
  color: var(--portal-muted);
  background: rgba(255, 255, 255, 0.72);
  border-bottom: 1px solid var(--portal-border);
  font-size: 12.5px;
}

.breadcrumb__item--current {
  color: var(--portal-ink);
  font-weight: 600;
}

.breadcrumb__sep {
  margin: 0 7px;
  color: var(--portal-border-strong);
}
</style>
