<template>
  <div class="ui-toast-region" role="region" aria-label="系统通知">
    <p class="sr-only" aria-live="polite" aria-atomic="true">{{ liveAnnouncement }}</p>
    <TransitionGroup name="ui-toast" tag="div" class="ui-toast-stack">
      <article
        v-for="item in toasts"
        :key="item.id"
        class="ui-toast"
        :class="`ui-toast--${item.tone}`"
        :data-testid="`ui-toast-${item.tone}`"
        @mouseenter="pauseToastTimer(item.id)"
        @mouseleave="resumeToastTimer(item.id)"
        @focusin="pauseToastTimer(item.id)"
        @focusout="resumeToastTimer(item.id)"
      >
        <div class="ui-toast__body">
          <strong class="ui-toast__title">{{ item.title }}</strong>
          <p v-if="item.detail" class="ui-toast__detail">{{ item.detail }}</p>
        </div>
        <div class="ui-toast__actions">
          <button
            v-if="item.action"
            type="button"
            class="ui-toast__action"
            @click="handleAction(item.id, item.action.onClick)"
          >
            {{ item.action.label }}
          </button>
          <button
            type="button"
            class="ui-toast__close"
            aria-label="关闭通知"
            @click="dismissToast(item.id)"
          >
            ×
          </button>
        </div>
      </article>
    </TransitionGroup>
  </div>
</template>

<script setup lang="ts">
import { useToast } from '@/composables/useToast'

const { toasts, liveAnnouncement, dismissToast, pauseToastTimer, resumeToastTimer } = useToast()

async function handleAction(id: number, handler: () => void | Promise<void>) {
  await handler()
  dismissToast(id)
}
</script>

<style scoped>
.ui-toast-region {
  position: fixed;
  right: 20px;
  bottom: 20px;
  z-index: 60;
  pointer-events: none;
  max-width: min(420px, calc(100vw - 32px));
}

.ui-toast-stack {
  display: grid;
  gap: 10px;
}

.ui-toast {
  pointer-events: auto;
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  padding: 12px 14px;
  border-radius: var(--portal-radius-md);
  border: 1px solid var(--portal-border);
  border-left-width: 4px;
  background: var(--portal-surface);
  color: var(--portal-ink);
  box-shadow: var(--portal-shadow-soft);
}

.ui-toast--info {
  border-left-color: var(--portal-primary);
}

.ui-toast--success {
  border-left-color: var(--portal-success);
}

.ui-toast--warning {
  border-left-color: var(--portal-warning);
}

.ui-toast--danger {
  border-left-color: var(--portal-danger);
}

.ui-toast__body {
  display: grid;
  gap: 2px;
  min-width: 0;
}

.ui-toast__title {
  font-size: 13px;
  font-weight: 700;
  color: var(--portal-ink);
}

.ui-toast__detail {
  margin: 0;
  font-size: 12px;
  line-height: 1.45;
  color: var(--portal-body);
}

.ui-toast__actions {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}

.ui-toast__action {
  min-height: 26px;
  padding: 0 9px;
  border-radius: var(--portal-radius-sm);
  border: 1px solid var(--portal-primary-border);
  background: var(--portal-primary-soft);
  color: var(--portal-primary-strong);
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
}

.ui-toast__close {
  display: grid;
  place-items: center;
  width: 26px;
  height: 26px;
  padding: 0;
  border: 1px solid transparent;
  border-radius: var(--portal-radius-sm);
  background: transparent;
  color: var(--portal-muted);
  font-size: 16px;
  line-height: 1;
  cursor: pointer;
}

.ui-toast__close:hover {
  background: var(--portal-surface-soft);
  color: var(--portal-ink);
}

.ui-toast-enter-active,
.ui-toast-leave-active {
  transition: opacity 0.18s ease, transform 0.18s ease;
}

.ui-toast-enter-from,
.ui-toast-leave-to {
  opacity: 0;
  transform: translateY(8px);
}

@media (prefers-reduced-motion: reduce) {
  .ui-toast-enter-active,
  .ui-toast-leave-active {
    transition: none;
  }
}
</style>
