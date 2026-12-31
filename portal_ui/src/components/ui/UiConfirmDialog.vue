<template>
  <UiDialog
    :open="open"
    :title="title"
    size="sm"
    closedby="closerequest"
    :test-id="testId"
    @close="$emit('cancel')"
  >
    <p v-if="message" class="ui-confirm__message">{{ message }}</p>

    <label v-if="mode === 'prompt'" class="ui-confirm__field">
      <span v-if="inputLabel">{{ inputLabel }}</span>
      <input
        ref="inputRef"
        v-model.trim="inputValue"
        type="text"
        class="ui-confirm__input"
        :placeholder="inputPlaceholder"
        data-testid="ui-confirm-input"
        @keydown.enter.prevent="handleConfirm"
      />
    </label>

    <template #footer>
      <button
        type="button"
        class="ui-btn"
        :autofocus="tone === 'danger' && mode === 'confirm'"
        data-testid="ui-confirm-cancel"
        @click="$emit('cancel')"
      >
        {{ cancelText }}
      </button>
      <button
        type="button"
        class="ui-btn"
        :class="tone === 'danger' ? 'ui-btn--danger' : 'ui-btn--primary'"
        :disabled="mode === 'prompt' && !inputValue"
        data-testid="ui-confirm-ok"
        @click="handleConfirm"
      >
        {{ confirmText }}
      </button>
    </template>
  </UiDialog>
</template>

<script setup lang="ts">
import { nextTick, ref, watch } from 'vue'

import UiDialog from './UiDialog.vue'

const props = withDefaults(
  defineProps<{
    open: boolean
    title: string
    message?: string
    mode?: 'confirm' | 'prompt'
    tone?: 'primary' | 'danger'
    confirmText?: string
    cancelText?: string
    inputLabel?: string
    inputPlaceholder?: string
    initialValue?: string
    testId?: string
  }>(),
  {
    message: '',
    mode: 'confirm',
    tone: 'primary',
    confirmText: '确认',
    cancelText: '取消',
    inputLabel: '',
    inputPlaceholder: '',
    initialValue: '',
    testId: 'ui-confirm-dialog',
  },
)

const emit = defineEmits<{
  confirm: [value: string]
  cancel: []
}>()

const inputValue = ref(props.initialValue)
const inputRef = ref<HTMLInputElement | null>(null)

watch(
  () => props.open,
  async (val) => {
    if (val) {
      inputValue.value = props.initialValue
      if (props.mode === 'prompt') {
        await nextTick()
        inputRef.value?.focus()
      }
    }
  },
)

function handleConfirm() {
  if (props.mode === 'prompt' && !inputValue.value) return
  emit('confirm', inputValue.value)
}
</script>

<style scoped>
.ui-confirm__message {
  margin: 0;
  color: var(--portal-body);
  font-size: 14px;
  line-height: 1.6;
}

.ui-confirm__field {
  display: grid;
  gap: 8px;
  margin-top: 12px;
  font-size: 13px;
  font-weight: 600;
  color: var(--portal-ink);
}

.ui-confirm__input {
  width: 100%;
  min-height: 38px;
  padding: 0 12px;
  border: 1px solid var(--portal-border);
  border-radius: var(--portal-radius-md);
  background: var(--portal-surface);
  color: var(--portal-ink);
}

.ui-confirm__input:focus {
  border-color: var(--portal-primary);
}
</style>
