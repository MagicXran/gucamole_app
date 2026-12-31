<template>
  <dialog
    ref="dialogRef"
    class="ui-dialog"
    :class="`ui-dialog--${size}`"
    :closedby="closedby"
    :aria-labelledby="title ? titleId : undefined"
    :aria-label="!title ? ariaLabel : undefined"
    :data-testid="testId"
    @cancel.prevent="handleCancel"
    @click="handleBackdropClick"
  >
    <div v-if="open" class="ui-dialog__shell">
      <header v-if="title || $slots.header" class="ui-dialog__header">
        <slot name="header">
          <div>
            <h2 :id="titleId" class="ui-dialog__title">{{ title }}</h2>
            <p v-if="subtitle" class="ui-dialog__subtitle">{{ subtitle }}</p>
          </div>
        </slot>
        <button
          v-if="showClose"
          type="button"
          class="ui-dialog__close"
          aria-label="关闭弹窗"
          data-testid="ui-dialog-close"
          @click="emitClose"
        >
          ×
        </button>
      </header>
      <div class="ui-dialog__body">
        <slot />
      </div>
      <footer v-if="$slots.footer" class="ui-dialog__footer">
        <slot name="footer" />
      </footer>
    </div>
  </dialog>
</template>

<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref, useId, watch } from 'vue'

const props = withDefaults(
  defineProps<{
    open: boolean
    title?: string
    subtitle?: string
    ariaLabel?: string
    size?: 'sm' | 'md' | 'lg' | 'xl'
    closedby?: 'any' | 'closerequest' | 'none'
    showClose?: boolean
    testId?: string
  }>(),
  {
    title: '',
    subtitle: '',
    ariaLabel: '对话框',
    size: 'md',
    closedby: 'closerequest',
    showClose: true,
    testId: undefined,
  },
)

const emit = defineEmits<{
  close: []
}>()

const dialogRef = ref<HTMLDialogElement | null>(null)
const titleId = `ui-dialog-${useId()}`

function emitClose() {
  if (props.closedby === 'none') return
  emit('close')
}

function handleCancel() {
  if (props.closedby === 'none') return
  emit('close')
}

function handleBackdropClick(event: MouseEvent) {
  if (props.closedby !== 'any') return
  const el = dialogRef.value
  if (!el || event.target !== el) return
  const rect = el.getBoundingClientRect()
  const outside =
    event.clientX < rect.left ||
    event.clientX > rect.right ||
    event.clientY < rect.top ||
    event.clientY > rect.bottom
  if (outside) {
    emit('close')
  }
}

function syncDialogState(isOpen: boolean) {
  const el = dialogRef.value
  if (!el) return
  if (isOpen) {
    if (!el.open) {
      if (typeof el.showModal === 'function') {
        try {
          el.showModal()
        } catch {
          el.setAttribute('open', '')
        }
      } else {
        el.setAttribute('open', '')
      }
    }
  } else if (el.open || el.hasAttribute('open')) {
    if (typeof el.close === 'function') {
      try {
        el.close()
      } catch {
        el.removeAttribute('open')
      }
    } else {
      el.removeAttribute('open')
    }
  }
}

watch(
  () => props.open,
  async (val) => {
    await nextTick()
    syncDialogState(val)
  },
)

onMounted(() => {
  syncDialogState(props.open)
})

onBeforeUnmount(() => {
  syncDialogState(false)
})
</script>

<style scoped>
.ui-dialog {
  padding: 0;
  border: 1px solid var(--portal-border);
  border-radius: var(--portal-radius-xl);
  background: var(--portal-surface);
  color: var(--portal-ink);
  box-shadow: var(--portal-shadow-dialog);
  max-height: calc(100dvh - 40px);
  width: min(560px, calc(100vw - 32px));
  overflow: hidden;
  opacity: 0;
  transform: translateY(6px) scale(0.99);
  transition: opacity 0.18s ease, transform 0.18s ease, overlay 0.18s allow-discrete, display 0.18s allow-discrete;
}

.ui-dialog[open] {
  display: grid;
  opacity: 1;
  transform: translateY(0) scale(1);
}

@starting-style {
  .ui-dialog[open] {
    opacity: 0;
    transform: translateY(6px) scale(0.99);
  }
}

.ui-dialog--sm {
  width: min(440px, calc(100vw - 32px));
}

.ui-dialog--md {
  width: min(580px, calc(100vw - 32px));
}

.ui-dialog--lg {
  width: min(760px, calc(100vw - 32px));
}

.ui-dialog--xl {
  width: min(960px, calc(100vw - 32px));
}

.ui-dialog__shell {
  display: grid;
  grid-template-rows: auto minmax(0, 1fr) auto;
  max-height: calc(100dvh - 42px);
}

.ui-dialog__header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  padding: 18px 22px 14px;
  border-bottom: 1px solid var(--portal-border);
  background: var(--portal-surface-subtle);
}

.ui-dialog__title {
  margin: 0;
  font-size: 17px;
  font-weight: 700;
  color: var(--portal-ink);
}

.ui-dialog__subtitle {
  margin: 4px 0 0;
  font-size: 13px;
  color: var(--portal-muted);
}

.ui-dialog__close {
  display: grid;
  place-items: center;
  width: 32px;
  height: 32px;
  border: 1px solid var(--portal-border);
  border-radius: var(--portal-radius-sm);
  background: var(--portal-surface);
  color: var(--portal-body);
  font-size: 18px;
  line-height: 1;
  cursor: pointer;
}

.ui-dialog__close:hover {
  border-color: var(--portal-border-strong);
  color: var(--portal-ink);
}

.ui-dialog__body {
  padding: 18px 22px;
  overflow-y: auto;
}

.ui-dialog__footer {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
  padding: 14px 22px;
  border-top: 1px solid var(--portal-border);
  background: var(--portal-surface-subtle);
}
</style>
