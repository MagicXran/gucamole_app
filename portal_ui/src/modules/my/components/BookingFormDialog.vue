<template>
  <UiDialog
    :open="open"
    title="新增资源预约"
    subtitle="登记仿真软件计划使用时段以便团队协同错峰，不硬锁死实时计算槽位。"
    size="md"
    test-id="booking-form-dialog"
    @close="$emit('close')"
  >
    <form id="booking-create-form" class="booking-form" data-testid="booking-form-submit" @submit.prevent="handleSubmit">
      <label class="booking-form__field">
        <span>仿真软件 / 资源</span>
        <input
          v-model.trim="form.app_name"
          list="booking-app-options"
          data-testid="booking-app-name"
          required
          maxlength="200"
          placeholder="选择或输入软件名称，例如 Fluent"
        />
        <datalist v-if="appOptions.length > 0" id="booking-app-options">
          <option v-for="option in appOptions" :key="option.name" :value="option.name" />
        </datalist>
      </label>

      <div class="booking-form__time-row">
        <label class="booking-form__field">
          <span>开始时间</span>
          <input
            v-model="form.scheduled_for"
            data-testid="booking-scheduled-for"
            required
            type="datetime-local"
          />
        </label>

        <label class="booking-form__field">
          <span>结束时间（可选，默认 +2 小时）</span>
          <input
            v-model="form.end_at"
            data-testid="booking-end-at"
            type="datetime-local"
            :min="form.scheduled_for || undefined"
          />
        </label>
      </div>

      <p v-if="conflicts.length > 0" class="booking-form__conflict" data-testid="booking-conflict-hint">
        该时段「{{ form.app_name }}」已有 {{ conflicts.length }} 条协同预约（{{ conflictSummary }}），仍可登记但建议错峰协商。
      </p>

      <label class="booking-form__field">
        <span>仿真用途（团队可见）</span>
        <input
          v-model.trim="form.purpose"
          data-testid="booking-purpose"
          required
          maxlength="255"
          placeholder="例如：连铸流场稳态算例复核"
        />
      </label>

      <label class="booking-form__field">
        <span>个人备注（仅本人与管理员可见）</span>
        <textarea
          v-model.trim="form.note"
          data-testid="booking-note"
          maxlength="1000"
          rows="3"
          placeholder="可选：模型位置、特殊计算工况说明"
        />
      </label>

      <p v-if="localError || errorMessage" class="booking-form__error" role="alert">
        {{ localError || errorMessage }}
      </p>
    </form>

    <template #footer>
      <button type="button" class="ui-btn" data-testid="booking-form-close" @click="$emit('close')">
        取消
      </button>
      <button type="submit" form="booking-create-form" class="ui-btn ui-btn--primary" :disabled="saving">
        {{ saving ? '提交中...' : '提交预约' }}
      </button>
    </template>
  </UiDialog>
</template>

<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'

import UiDialog from '@/components/ui/UiDialog.vue'
import type { BookingCreatePayload, BookingRecord } from '@/modules/my/types/bookings'
import { detectBookingConflicts, parseBookingDateTime } from '@/modules/my/utils/bookingCalendar'

const props = withDefaults(
  defineProps<{
    open: boolean
    saving: boolean
    errorMessage: string
    appOptions?: Array<{ name: string; pool_id?: number | null; app_id?: number | null }>
    existingBookings?: BookingRecord[]
    initialStartAt?: string
    initialEndAt?: string
    initialAppName?: string
  }>(),
  {
    appOptions: () => [],
    existingBookings: () => [],
    initialStartAt: '',
    initialEndAt: '',
    initialAppName: '',
  },
)

const emit = defineEmits<{
  close: []
  submit: [payload: BookingCreatePayload]
}>()

const localError = ref('')
const form = reactive({
  app_name: '',
  scheduled_for: '',
  end_at: '',
  purpose: '',
  note: '',
})

const conflicts = computed(() =>
  detectBookingConflicts(props.existingBookings, form.app_name, form.scheduled_for, form.end_at),
)

const conflictSummary = computed(() =>
  conflicts.value
    .slice(0, 3)
    .map((item) => item.user_display_name || `用户#${item.user_id}`)
    .join('、'),
)

function resetForm() {
  localError.value = ''
  form.app_name = props.initialAppName || ''
  form.scheduled_for = props.initialStartAt || ''
  form.end_at = props.initialEndAt || ''
  form.purpose = ''
  form.note = ''
}

function handleSubmit() {
  localError.value = ''
  if (form.end_at) {
    const s = parseBookingDateTime(form.scheduled_for)
    const e = parseBookingDateTime(form.end_at)
    if (s && e && e.getTime() <= s.getTime()) {
      localError.value = '结束时间必须晚于开始时间'
      return
    }
  }

  const matchedOption = props.appOptions.find(
    (item) => item.name.trim().toLowerCase() === form.app_name.trim().toLowerCase(),
  )

  const payload: BookingCreatePayload = {
    app_name: form.app_name,
    scheduled_for: form.scheduled_for,
    purpose: form.purpose,
    note: form.note,
  }
  if (form.end_at) {
    payload.start_at = form.scheduled_for
    payload.end_at = form.end_at
  }
  if (matchedOption?.pool_id) {
    payload.pool_id = matchedOption.pool_id
  }
  if (matchedOption?.app_id) {
    payload.app_id = matchedOption.app_id
  }
  emit('submit', payload)
}

watch(
  () => props.open,
  (open) => {
    if (open) {
      resetForm()
    }
  },
)
</script>

<style scoped>
.booking-form {
  display: grid;
  gap: 14px;
}

.booking-form__time-row {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.booking-form__field {
  display: grid;
  gap: 6px;
  font-size: 13px;
  font-weight: 600;
  color: var(--portal-ink);
}

.booking-form__field input,
.booking-form__field textarea {
  width: 100%;
  padding: 9px 12px;
  border: 1px solid var(--portal-border);
  border-radius: var(--portal-radius-md);
  background: var(--portal-surface);
  color: var(--portal-ink);
}

.booking-form__field input:focus,
.booking-form__field textarea:focus {
  outline: none;
  border-color: var(--portal-primary);
  box-shadow: 0 0 0 3px var(--portal-primary-soft);
}

.booking-form__conflict {
  margin: 0;
  padding: 10px 12px;
  border-radius: var(--portal-radius-md);
  border: 1px solid var(--portal-warning-border);
  background: var(--portal-warning-surface);
  color: var(--portal-warning);
  font-size: 12.5px;
  font-weight: 600;
}

.booking-form__error {
  margin: 0;
  padding: 10px 12px;
  border-radius: var(--portal-radius-md);
  border: 1px solid var(--portal-danger-border);
  background: var(--portal-danger-surface);
  color: var(--portal-danger);
  font-size: 13px;
}

@media (max-width: 600px) {
  .booking-form__time-row {
    grid-template-columns: 1fr;
  }
}
</style>
