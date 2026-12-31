<template>
  <span class="ui-badge" :class="`ui-badge--${tone}`">
    <span class="ui-badge__dot" aria-hidden="true" />
    <span><slot>{{ label }}</slot></span>
  </span>
</template>

<script setup lang="ts">
withDefaults(
  defineProps<{
    label?: string
    tone?: 'success' | 'warning' | 'danger' | 'info' | 'neutral'
  }>(),
  {
    label: '',
    tone: 'neutral',
  },
)
</script>

<style scoped>
.ui-badge {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-height: 24px;
  padding: 2px 9px;
  border-radius: var(--portal-radius-sm);
  border: 1px solid var(--portal-border);
  background: var(--portal-surface-soft);
  color: var(--portal-body);
  font-size: 12px;
  font-weight: 600;
  white-space: nowrap;
}

.ui-badge__dot {
  width: 6px;
  height: 6px;
  border-radius: 999px;
  background: currentColor;
  flex-shrink: 0;
}

.ui-badge--success {
  border-color: var(--portal-success-border);
  background: var(--portal-success-surface);
  color: var(--portal-success);
}

.ui-badge--warning {
  border-color: var(--portal-warning-border);
  background: var(--portal-warning-surface);
  color: var(--portal-warning);
}

.ui-badge--danger {
  border-color: var(--portal-danger-border);
  background: var(--portal-danger-surface);
  color: var(--portal-danger);
}

.ui-badge--info {
  border-color: var(--portal-primary-border);
  background: var(--portal-primary-soft);
  color: var(--portal-primary);
}
</style>
