<template>
  <section class="booking-view ui-surface">
    <header class="booking-view__header">
      <div>
        <h1>资源预约</h1>
        <p>按日、周、月维度查看团队仿真软件预约排班，点击空白时段即可快速登记；我的预约与他人预约清晰双色区分。</p>
      </div>
      <div class="booking-view__header-actions">
        <div class="booking-legend" aria-label="预约颜色图例">
          <span class="booking-legend__item booking-legend__item--mine">
            <span class="booking-legend__swatch booking-legend__swatch--mine" aria-hidden="true" />
            我的预约
          </span>
          <span class="booking-legend__item booking-legend__item--other">
            <span class="booking-legend__swatch booking-legend__swatch--other" aria-hidden="true" />
            他人预约
          </span>
        </div>
        <button
          type="button"
          class="ui-btn ui-btn--primary"
          data-testid="booking-open-create"
          @click="openCreateModal()"
        >
          + 新增预约
        </button>
      </div>
    </header>

    <div class="booking-toolbar">
      <div class="booking-toolbar__nav">
        <button type="button" class="ui-btn" data-testid="booking-nav-today" @click="goToday">今天</button>
        <div class="booking-toolbar__arrows">
          <button type="button" class="ui-btn" aria-label="上一周期" data-testid="booking-nav-prev" @click="shiftRange(-1)">
            ‹
          </button>
          <button type="button" class="ui-btn" aria-label="下一周期" data-testid="booking-nav-next" @click="shiftRange(1)">
            ›
          </button>
        </div>
        <h2 class="booking-toolbar__title ui-tabular" data-testid="booking-range-title">{{ calendarWindow.title }}</h2>
      </div>

      <div class="booking-toolbar__filters">
        <select v-model="selectedAppFilter" class="booking-select" aria-label="按软件筛选" data-testid="booking-app-filter">
          <option value="">全部仿真软件</option>
          <option v-for="name in availableAppNames" :key="name" :value="name">{{ name }}</option>
        </select>

        <label class="booking-toggle">
          <input v-model="onlyMine" type="checkbox" data-testid="booking-only-mine" />
          <span>仅看我的</span>
        </label>

        <div class="booking-mode-switch" role="tablist" aria-label="日历维度切换">
          <button
            v-for="mode in viewModes"
            :key="mode.value"
            type="button"
            role="tab"
            :aria-selected="viewMode === mode.value ? 'true' : 'false'"
            class="booking-mode-switch__btn"
            :class="{ 'booking-mode-switch__btn--active': viewMode === mode.value }"
            :data-testid="`booking-view-${mode.value}`"
            @click="setViewMode(mode.value)"
          >
            {{ mode.label }}
          </button>
        </div>
      </div>
    </div>

    <div class="booking-metrics ui-tabular" aria-label="预约排班概览" data-testid="booking-metrics">
      <div class="booking-metric">
        <span>当前窗口总预约</span>
        <strong>{{ windowBookingsCount }}</strong>
      </div>
      <div class="booking-metric booking-metric--mine">
        <span>我的预约</span>
        <strong>{{ myWindowBookingsCount }}</strong>
      </div>
      <div class="booking-metric">
        <span>他人预约</span>
        <strong>{{ otherWindowBookingsCount }}</strong>
      </div>
    </div>

    <p v-if="bookingsStore.errorMessage" class="booking-view__error" role="alert">
      {{ bookingsStore.errorMessage }}
    </p>

    <div v-if="bookingsStore.loading" class="booking-view__empty">正在加载排班数据...</div>

    <template v-else>
      <!-- 日视图：24h 主工作时段逐小时时间轴 -->
      <div v-if="viewMode === 'day'" class="calendar-day" data-testid="calendar-day-view">
        <div
          v-for="hour in CALENDAR_HOURS"
          :key="hour"
          class="calendar-day__row"
          :class="{ 'calendar-day__row--now': isCurrentHourRow(calendarWindow.days[0], hour) }"
        >
          <div class="calendar-day__hour ui-tabular">
            <span>{{ formatHour(hour) }}</span>
            <span v-if="isCurrentHourRow(calendarWindow.days[0], hour)" class="calendar-day__now-pill">现在</span>
          </div>
          <div
            class="calendar-day__slot"
            :data-testid="`day-slot-${hour}`"
            @click="openCreateForSlot(calendarWindow.days[0], hour)"
          >
            <button
              v-for="booking in bookingsForHourSlot(filteredBookings, calendarWindow.days[0], hour)"
              :key="`${hour}-${booking.id}`"
              type="button"
              class="booking-chip"
              :class="bookingChipClass(booking)"
              :data-testid="`booking-item-${booking.id}`"
              @click.stop="selectedBooking = booking"
            >
              <span class="booking-chip__owner">{{ ownerTag(booking) }}</span>
              <strong class="booking-chip__app">{{ booking.app_name }}</strong>
              <span class="booking-chip__time ui-tabular">{{ formatTimeRange(booking) }}</span>
              <span class="booking-chip__purpose">{{ booking.purpose }}</span>
            </button>
            <span
              v-if="bookingsForHourSlot(filteredBookings, calendarWindow.days[0], hour).length === 0"
              class="calendar-day__hint"
            >
              点击空白时段预约
            </span>
          </div>
        </div>
      </div>

      <!-- 周视图：周一至周日 7 列排班网格 -->
      <div v-else-if="viewMode === 'week'" class="calendar-week" data-testid="calendar-week-view">
        <div class="calendar-week__grid">
          <div
            v-for="(day, dayIdx) in calendarWindow.days"
            :key="formatDateKey(day)"
            class="calendar-week__col"
            :class="{ 'calendar-week__col--today': isToday(day) }"
          >
            <header class="calendar-week__col-head">
              <div>
                <span class="calendar-week__weekday">{{ WEEKDAY_LABELS[dayIdx] }}</span>
                <strong class="calendar-week__date ui-tabular">{{ day.getMonth() + 1 }}/{{ day.getDate() }}</strong>
              </div>
              <button
                type="button"
                class="calendar-week__add"
                :title="`预约 ${formatDateKey(day)}`"
                @click="openCreateForSlot(day, 9)"
              >
                +
              </button>
            </header>

            <div class="calendar-week__items">
              <button
                v-for="booking in bookingsForDay(filteredBookings, day)"
                :key="booking.id"
                type="button"
                class="booking-event"
                :class="bookingChipClass(booking)"
                :data-testid="`booking-item-${booking.id}`"
                @click="selectedBooking = booking"
              >
                <div class="booking-event__top">
                  <span class="booking-chip__owner">{{ ownerTag(booking) }}</span>
                  <span class="booking-event__time ui-tabular">{{ formatTimeRange(booking) }}</span>
                </div>
                <strong class="booking-event__app">{{ booking.app_name }}</strong>
                <span class="booking-event__purpose">{{ booking.purpose }}</span>
              </button>

              <p v-if="bookingsForDay(filteredBookings, day).length === 0" class="calendar-week__empty">
                空闲
              </p>
            </div>
          </div>
        </div>
      </div>

      <!-- 月视图：标准 7×6 月历网格 -->
      <div v-else class="calendar-month" data-testid="calendar-month-view">
        <div class="calendar-month__weekdays">
          <div v-for="label in WEEKDAY_LABELS" :key="label" class="calendar-month__weekday">{{ label }}</div>
        </div>
        <div class="calendar-month__grid">
          <div
            v-for="day in calendarWindow.days"
            :key="formatDateKey(day)"
            class="calendar-month__cell"
            :class="{
              'calendar-month__cell--outside': day.getMonth() !== anchorDate.getMonth(),
              'calendar-month__cell--today': isToday(day),
            }"
            @click="openCreateForSlot(day, 9)"
          >
            <div class="calendar-month__cell-head">
              <button
                type="button"
                class="calendar-month__day-num ui-tabular"
                @click.stop="drillIntoDay(day)"
              >
                {{ day.getDate() }}
              </button>
              <span
                v-if="bookingsForDay(filteredBookings, day).length > 0"
                class="calendar-month__count ui-tabular"
              >
                {{ bookingsForDay(filteredBookings, day).length }}
              </span>
            </div>

            <div class="calendar-month__events">
              <button
                v-for="booking in bookingsForDay(filteredBookings, day).slice(0, 3)"
                :key="booking.id"
                type="button"
                class="booking-pill"
                :class="bookingChipClass(booking)"
                :data-testid="`booking-item-${booking.id}`"
                @click.stop="selectedBooking = booking"
              >
                <span class="booking-pill__tag">{{ mineFlag(booking) ? '我' : (booking.user_display_name || '他') }}</span>
                <span class="booking-pill__text">{{ booking.app_name }}</span>
              </button>
              <button
                v-if="bookingsForDay(filteredBookings, day).length > 3"
                type="button"
                class="calendar-month__more"
                @click.stop="drillIntoDay(day)"
              >
                +{{ bookingsForDay(filteredBookings, day).length - 3 }} 条更多
              </button>
            </div>
          </div>
        </div>
      </div>

      <!-- 底部精简排班明细列表（便于快速浏览/取消及屏幕阅读器顺序访问） -->
      <section class="booking-summary" aria-label="当前窗口预约明细">
        <header class="booking-summary__head">
          <h3>当前时间段预约记录（{{ filteredBookings.length }}）</h3>
          <span class="booking-summary__meta">蓝色实线为你的预约，灰色虚线为他人预约</span>
        </header>
        <div v-if="filteredBookings.length === 0" class="booking-view__empty">当前筛选条件下暂无预约登记</div>
        <div v-else class="booking-summary__list">
          <article
            v-for="booking in filteredBookings"
            :key="booking.id"
            class="booking-row"
            :class="bookingChipClass(booking)"
          >
            <div class="booking-row__main">
              <div class="booking-row__title">
                <span class="booking-chip__owner">{{ ownerTag(booking) }}</span>
                <strong>{{ booking.app_name }}</strong>
                <UiStatusBadge
                  :label="booking.status === 'active' ? '有效' : '已取消'"
                  :tone="booking.status === 'active' ? 'success' : 'neutral'"
                />
              </div>
              <p class="booking-row__purpose">{{ booking.purpose }}</p>
              <div class="booking-row__meta ui-tabular">
                <span>时段：{{ booking.start_at || booking.scheduled_for }} ~ {{ booking.end_at || '-' }}</span>
                <span v-if="booking.user_department">部门：{{ booking.user_department }}</span>
                <span v-if="booking.cancelled_at">取消于：{{ booking.cancelled_at }}</span>
              </div>
            </div>
            <div class="booking-row__actions">
              <button
                type="button"
                class="ui-btn"
                :data-testid="`booking-view-${booking.id}`"
                @click="selectedBooking = booking"
              >
                查看
              </button>
              <button
                v-if="booking.status === 'active' && canCancel(booking)"
                type="button"
                class="ui-btn ui-btn--danger"
                :data-testid="`booking-cancel-${booking.id}`"
                :disabled="bookingsStore.cancellingId === booking.id"
                @click="handleCancel(booking.id)"
              >
                {{ bookingsStore.cancellingId === booking.id ? '取消中...' : '取消预约' }}
              </button>
            </div>
          </article>
        </div>
      </section>
    </template>

    <!-- 预约详情弹窗 -->
    <UiDialog
      :open="Boolean(selectedBooking)"
      :title="selectedBooking ? `${selectedBooking.app_name} · 预约详情` : '预约详情'"
      size="sm"
      closedby="any"
      test-id="booking-detail"
      @close="selectedBooking = null"
    >
      <dl v-if="selectedBooking" class="booking-detail-dl ui-tabular">
        <div>
          <dt>归属</dt>
          <dd>{{ ownerTag(selectedBooking) }}{{ selectedBooking.user_department ? `（${selectedBooking.user_department}）` : '' }}</dd>
        </div>
        <div>
          <dt>预约时段</dt>
          <dd>{{ selectedBooking.start_at || selectedBooking.scheduled_for }} 至 {{ selectedBooking.end_at || '-' }}</dd>
        </div>
        <div>
          <dt>用途</dt>
          <dd>{{ selectedBooking.purpose }}</dd>
        </div>
        <div v-if="mineFlag(selectedBooking) || sessionStore.user?.is_admin">
          <dt>个人备注</dt>
          <dd>{{ selectedBooking.note || '无' }}</dd>
        </div>
        <div>
          <dt>状态</dt>
          <dd>{{ selectedBooking.status === 'active' ? '有效' : '已取消' }}</dd>
        </div>
      </dl>
      <template #footer>
        <button type="button" class="ui-btn" @click="selectedBooking = null">关闭详情</button>
        <button
          v-if="selectedBooking"
          type="button"
          class="ui-btn"
          data-testid="booking-export-ics"
          @click="handleExportIcs(selectedBooking)"
        >
          导出 .ics 日历
        </button>
        <button
          v-if="selectedBooking && selectedBooking.status === 'active' && canCancel(selectedBooking)"
          type="button"
          class="ui-btn ui-btn--danger"
          :disabled="bookingsStore.cancellingId === selectedBooking.id"
          @click="handleCancel(selectedBooking.id)"
        >
          取消此预约
        </button>
      </template>
    </UiDialog>

    <BookingFormDialog
      :open="dialogOpen"
      :saving="bookingsStore.saving"
      :error-message="bookingsStore.formErrorMessage"
      :app-options="appOptions"
      :existing-bookings="bookingsStore.bookings"
      :initial-start-at="draftStartAt"
      :initial-end-at="draftEndAt"
      :initial-app-name="selectedAppFilter"
      @close="dialogOpen = false"
      @submit="handleCreate"
    />
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import UiDialog from '@/components/ui/UiDialog.vue'
import UiStatusBadge from '@/components/ui/UiStatusBadge.vue'
import { pushToast } from '@/composables/useToast'
import BookingFormDialog from '@/modules/my/components/BookingFormDialog.vue'
import { useBookingsStore } from '@/modules/my/stores/bookings'
import type { BookingCalendarViewMode, BookingCreatePayload, BookingRecord } from '@/modules/my/types/bookings'
import {
  bookingsForDay,
  bookingsForHourSlot,
  bookingsOverlappingRange,
  CALENDAR_HOURS,
  downloadBookingIcs,
  formatDateKey,
  formatDateTimeLocal,
  formatTimeRange,
  getCalendarWindow,
  isBookingMine,
  shiftAnchorDate,
  WEEKDAY_LABELS,
} from '@/modules/my/utils/bookingCalendar'
import { useComputeStore } from '@/stores/compute'
import { useSessionStore } from '@/stores/session'

const bookingsStore = useBookingsStore()
const computeStore = useComputeStore()
const sessionStore = useSessionStore()

const viewModes: Array<{ value: BookingCalendarViewMode; label: string }> = [
  { value: 'day', label: '日' },
  { value: 'week', label: '周' },
  { value: 'month', label: '月' },
]

const viewMode = ref<BookingCalendarViewMode>('week')
const anchorDate = ref<Date>(new Date())
const selectedAppFilter = ref('')
const onlyMine = ref(false)
const dialogOpen = ref(false)
const selectedBooking = ref<BookingRecord | null>(null)
const draftStartAt = ref('')
const draftEndAt = ref('')

const calendarWindow = computed(() => getCalendarWindow(viewMode.value, anchorDate.value))
const currentUserId = computed(() => sessionStore.user?.user_id ?? null)

const appOptions = computed(() =>
  computeStore.apps.map((app) => ({
    name: app.name,
    pool_id: app.capacity_pool_id ?? app.pool_id ?? null,
    app_id: app.id,
  })),
)

const availableAppNames = computed(() => {
  const names = new Set<string>()
  for (const app of computeStore.apps) {
    if (app.name) names.add(app.name)
  }
  for (const booking of bookingsStore.bookings) {
    if (booking.app_name) names.add(booking.app_name)
  }
  return [...names].sort((a, b) => a.localeCompare(b, 'zh-CN'))
})

const filteredBookings = computed(() =>
  bookingsStore.bookings.filter((booking) => {
    if (selectedAppFilter.value && booking.app_name !== selectedAppFilter.value) {
      return false
    }
    if (onlyMine.value && !mineFlag(booking)) {
      return false
    }
    return true
  }),
)

const windowScopedBookings = computed(() =>
  bookingsOverlappingRange(filteredBookings.value, calendarWindow.value.start, calendarWindow.value.end),
)
const windowBookingsCount = computed(() => windowScopedBookings.value.length)
const myWindowBookingsCount = computed(() => windowScopedBookings.value.filter((item) => mineFlag(item)).length)
const otherWindowBookingsCount = computed(() => windowBookingsCount.value - myWindowBookingsCount.value)

function mineFlag(booking: BookingRecord): boolean {
  return isBookingMine(booking, currentUserId.value)
}

function canCancel(booking: BookingRecord): boolean {
  return mineFlag(booking) || Boolean(sessionStore.user?.is_admin)
}

function ownerTag(booking: BookingRecord): string {
  if (mineFlag(booking)) return '我'
  return booking.user_display_name || `用户#${booking.user_id}`
}

function bookingChipClass(booking: BookingRecord) {
  return {
    'booking-tone--mine': mineFlag(booking),
    'booking-tone--other': !mineFlag(booking),
    'booking-tone--cancelled': booking.status !== 'active',
  }
}

function formatHour(hour: number): string {
  return `${String(hour).padStart(2, '0')}:00`
}

function isToday(day: Date): boolean {
  return formatDateKey(day) === formatDateKey(new Date())
}

function isCurrentHourRow(day: Date, hour: number): boolean {
  const now = new Date()
  return formatDateKey(day) === formatDateKey(now) && now.getHours() === hour
}

function handleExportIcs(booking: BookingRecord) {
  downloadBookingIcs(booking)
  pushToast({
    title: '已导出日历文件 (.ics)',
    detail: `${booking.app_name}，可直接导入 Outlook 或系统日历`,
    tone: 'success',
    durationMs: 3200,
  })
}

function setViewMode(mode: BookingCalendarViewMode) {
  viewMode.value = mode
}

function shiftRange(step: -1 | 1) {
  anchorDate.value = shiftAnchorDate(anchorDate.value, viewMode.value, step)
}

function goToday() {
  anchorDate.value = new Date()
}

function drillIntoDay(day: Date) {
  anchorDate.value = new Date(day.getTime())
  viewMode.value = 'day'
}

function openCreateModal() {
  draftStartAt.value = ''
  draftEndAt.value = ''
  dialogOpen.value = true
}

function openCreateForSlot(day: Date, hour: number) {
  const start = new Date(day.getFullYear(), day.getMonth(), day.getDate(), hour, 0, 0, 0)
  const end = new Date(start.getTime() + 2 * 60 * 60 * 1000)
  draftStartAt.value = formatDateTimeLocal(start)
  draftEndAt.value = formatDateTimeLocal(end)
  dialogOpen.value = true
}

async function handleCreate(payload: BookingCreatePayload) {
  const booking = await bookingsStore.createBooking(payload)
  if (booking) {
    selectedBooking.value = booking
    dialogOpen.value = false
    pushToast({
      title: '预约登记成功',
      detail: `${booking.app_name}（${formatTimeRange(booking)}）`,
      tone: 'success',
    })
  }
}

async function handleCancel(bookingId: number) {
  const booking = await bookingsStore.cancelBooking(bookingId)
  if (booking && selectedBooking.value?.id === booking.id) {
    selectedBooking.value = booking
  }
  if (booking) {
    pushToast({
      title: '已取消预约',
      detail: booking.app_name,
      tone: 'info',
    })
  }
}

onMounted(async () => {
  if (!bookingsStore.loaded) {
    await bookingsStore.loadBookings()
  }
  if (!computeStore.loaded && computeStore.apps.length === 0) {
    try {
      await computeStore.loadApps()
    } catch {
      // ignore if compute catalog unavailable in isolated tests
    }
  }
})
</script>

<style scoped>
.booking-view {
  display: grid;
  gap: 18px;
  padding: 22px 24px;
}

.booking-view__header {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: flex-start;
  gap: 14px;
}

.booking-metrics {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
}

.booking-metric {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
  padding: 10px 14px;
  border-radius: var(--portal-radius-md);
  border: 1px solid var(--portal-border);
  background: var(--portal-surface-subtle);
}

.booking-metric span {
  font-size: 12px;
  color: var(--portal-muted);
}

.booking-metric strong {
  font-size: 18px;
  font-weight: 800;
  color: var(--portal-ink);
}

.booking-metric--mine {
  border-color: var(--portal-primary-border);
  background: var(--portal-primary-soft);
}

.booking-metric--mine strong {
  color: var(--portal-primary-strong);
}

.calendar-day__row--now {
  background: color-mix(in oklab, var(--portal-primary) 5%, white);
  box-shadow: inset 3px 0 0 var(--portal-primary);
}

.calendar-day__now-pill {
  display: inline-block;
  margin-left: 6px;
  padding: 1px 5px;
  border-radius: 4px;
  background: var(--portal-primary);
  color: #ffffff;
  font-size: 10px;
  font-weight: 700;
  vertical-align: middle;
}

.booking-view__header h1 {
  margin: 0;
  font-size: 24px;
  font-weight: 700;
}

.booking-view__header p {
  margin: 6px 0 0;
  font-size: 13.5px;
  color: var(--portal-muted);
}

.booking-view__header-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 14px;
}

.booking-legend {
  display: inline-flex;
  align-items: center;
  gap: 14px;
  padding: 6px 12px;
  border-radius: var(--portal-radius-md);
  border: 1px solid var(--portal-border);
  background: var(--portal-surface-subtle);
  font-size: 12.5px;
  font-weight: 600;
  color: var(--portal-body);
}

.booking-legend__item {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.booking-legend__swatch {
  width: 14px;
  height: 12px;
  border-radius: 3px;
}

.booking-legend__swatch--mine {
  background: var(--portal-booking-mine-bg);
  border: 1px solid var(--portal-booking-mine-border);
  border-left: 3.5px solid var(--portal-booking-mine-border);
}

.booking-legend__swatch--other {
  background: var(--portal-booking-other-bg);
  border: 1px dashed var(--portal-booking-other-border);
  border-left: 3.5px dashed var(--portal-booking-other-border);
}

.booking-toolbar {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  padding: 12px 14px;
  border-radius: var(--portal-radius-md);
  border: 1px solid var(--portal-border);
  background: var(--portal-surface-subtle);
}

.booking-toolbar__nav,
.booking-toolbar__filters {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
}

.booking-toolbar__arrows {
  display: inline-flex;
  gap: 4px;
}

.booking-toolbar__title {
  margin: 0 0 0 4px;
  font-size: 16px;
  font-weight: 700;
}

.booking-select {
  min-height: 36px;
  padding: 0 10px;
  border: 1px solid var(--portal-border);
  border-radius: var(--portal-radius-md);
  background: var(--portal-surface);
  color: var(--portal-ink);
  font-size: 13px;
}

.booking-toggle {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  font-weight: 600;
  color: var(--portal-body);
  cursor: pointer;
}

.booking-mode-switch {
  display: inline-flex;
  padding: 2px;
  border-radius: var(--portal-radius-md);
  border: 1px solid var(--portal-border);
  background: var(--portal-surface-soft);
}

.booking-mode-switch__btn {
  min-width: 44px;
  min-height: 30px;
  padding: 0 12px;
  border: none;
  border-radius: var(--portal-radius-sm);
  background: transparent;
  color: var(--portal-body);
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
}

.booking-mode-switch__btn--active {
  background: var(--portal-surface);
  color: var(--portal-primary);
  box-shadow: var(--portal-shadow-xs);
}

/* 双色区分核心类：我的预约（钴蓝实线）vs 他人预约（岩灰虚线） */
.booking-tone--mine {
  background: var(--portal-booking-mine-bg);
  border: 1px solid color-mix(in oklab, var(--portal-booking-mine-border) 35%, white);
  border-left: 3.5px solid var(--portal-booking-mine-border);
  color: var(--portal-booking-mine-ink);
}

.booking-tone--other {
  background: var(--portal-booking-other-bg);
  border: 1px solid var(--portal-border);
  border-left: 3.5px dashed var(--portal-booking-other-border);
  color: var(--portal-booking-other-ink);
}

.booking-tone--cancelled {
  opacity: 0.56;
  text-decoration: line-through;
}

.booking-chip__owner {
  display: inline-flex;
  align-items: center;
  padding: 1px 6px;
  border-radius: 4px;
  font-size: 11px;
  font-weight: 700;
  white-space: nowrap;
}

.booking-tone--mine .booking-chip__owner {
  background: var(--portal-booking-mine-border);
  color: #ffffff;
}

.booking-tone--other .booking-chip__owner {
  background: #cbd5e1;
  color: #1e293b;
}

/* 日视图 */
.calendar-day {
  display: grid;
  border: 1px solid var(--portal-border);
  border-radius: var(--portal-radius-md);
  overflow: hidden;
}

.calendar-day__row {
  display: grid;
  grid-template-columns: 76px minmax(0, 1fr);
  border-bottom: 1px solid var(--portal-border);
}

.calendar-day__row:last-child {
  border-bottom: none;
}

.calendar-day__hour {
  padding: 10px 12px;
  background: var(--portal-surface-subtle);
  border-right: 1px solid var(--portal-border);
  color: var(--portal-muted);
  font-size: 12px;
  font-weight: 600;
}

.calendar-day__slot {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  min-height: 44px;
  padding: 6px 10px;
  background: var(--portal-surface);
  cursor: pointer;
}

.calendar-day__slot:hover {
  background: var(--portal-surface-subtle);
}

.calendar-day__hint {
  font-size: 12px;
  color: var(--portal-muted);
  opacity: 0;
  transition: opacity 0.14s ease;
}

.calendar-day__slot:hover .calendar-day__hint {
  opacity: 1;
}

.booking-chip {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 6px 10px;
  border-radius: var(--portal-radius-sm);
  font-size: 12.5px;
  cursor: pointer;
  text-align: left;
}

.booking-chip__purpose {
  color: var(--portal-body);
}

/* 周视图 */
.calendar-week__grid {
  display: grid;
  grid-template-columns: repeat(7, minmax(0, 1fr));
  gap: 10px;
}

.calendar-week__col {
  display: grid;
  grid-template-rows: auto minmax(180px, 1fr);
  border: 1px solid var(--portal-border);
  border-radius: var(--portal-radius-md);
  background: var(--portal-surface);
  overflow: hidden;
}

.calendar-week__col--today {
  border-color: var(--portal-primary);
}

.calendar-week__col-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 8px 10px;
  background: var(--portal-surface-subtle);
  border-bottom: 1px solid var(--portal-border);
}

.calendar-week__col--today .calendar-week__col-head {
  background: var(--portal-primary-soft);
}

.calendar-week__weekday {
  display: block;
  font-size: 11px;
  color: var(--portal-muted);
}

.calendar-week__date {
  font-size: 13.5px;
  color: var(--portal-ink);
}

.calendar-week__add {
  width: 24px;
  height: 24px;
  border: 1px solid var(--portal-border);
  border-radius: var(--portal-radius-sm);
  background: var(--portal-surface);
  color: var(--portal-body);
  cursor: pointer;
  line-height: 1;
}

.calendar-week__items {
  display: grid;
  align-content: start;
  gap: 6px;
  padding: 8px;
}

.booking-event {
  display: grid;
  gap: 3px;
  padding: 7px 8px;
  border-radius: var(--portal-radius-sm);
  text-align: left;
  cursor: pointer;
  font-size: 12px;
}

.booking-event__top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 4px;
}

.booking-event__time {
  font-size: 11px;
  opacity: 0.85;
}

.booking-event__app {
  font-size: 12.5px;
}

.booking-event__purpose {
  font-size: 11.5px;
  color: var(--portal-body);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.calendar-week__empty {
  margin: 18px 0;
  text-align: center;
  font-size: 12px;
  color: var(--portal-muted);
}

/* 月视图 */
.calendar-month {
  border: 1px solid var(--portal-border);
  border-radius: var(--portal-radius-md);
  overflow: hidden;
}

.calendar-month__weekdays {
  display: grid;
  grid-template-columns: repeat(7, minmax(0, 1fr));
  background: var(--portal-surface-subtle);
  border-bottom: 1px solid var(--portal-border);
}

.calendar-month__weekday {
  padding: 8px 10px;
  font-size: 12px;
  font-weight: 700;
  color: var(--portal-muted);
  text-align: center;
}

.calendar-month__grid {
  display: grid;
  grid-template-columns: repeat(7, minmax(0, 1fr));
}

.calendar-month__cell {
  min-height: 108px;
  padding: 6px;
  border-right: 1px solid var(--portal-border);
  border-bottom: 1px solid var(--portal-border);
  background: var(--portal-surface);
  display: grid;
  align-content: start;
  gap: 4px;
  cursor: pointer;
}

.calendar-month__cell:nth-child(7n) {
  border-right: none;
}

.calendar-month__cell--outside {
  background: var(--portal-surface-subtle);
  color: var(--portal-muted);
}

.calendar-month__cell--today {
  background: color-mix(in oklab, var(--portal-primary) 5%, white);
}

.calendar-month__cell-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.calendar-month__day-num {
  border: none;
  background: transparent;
  padding: 2px 6px;
  border-radius: var(--portal-radius-sm);
  font-size: 12.5px;
  font-weight: 700;
  color: inherit;
  cursor: pointer;
}

.calendar-month__cell--today .calendar-month__day-num {
  background: var(--portal-primary);
  color: #ffffff;
}

.calendar-month__count {
  font-size: 11px;
  color: var(--portal-muted);
}

.calendar-month__events {
  display: grid;
  gap: 3px;
}

.booking-pill {
  display: flex;
  align-items: center;
  gap: 4px;
  width: 100%;
  padding: 2px 6px;
  border-radius: 4px;
  font-size: 11.5px;
  text-align: left;
  cursor: pointer;
  overflow: hidden;
}

.booking-pill__tag {
  font-weight: 700;
  flex-shrink: 0;
}

.booking-pill__text {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.calendar-month__more {
  border: none;
  background: transparent;
  padding: 2px 4px;
  text-align: left;
  color: var(--portal-primary);
  font-size: 11px;
  font-weight: 600;
  cursor: pointer;
}

/* 明细摘要 */
.booking-summary {
  display: grid;
  gap: 12px;
  padding-top: 8px;
  border-top: 1px solid var(--portal-border);
}

.booking-summary__head {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
}

.booking-summary__head h3 {
  margin: 0;
  font-size: 15px;
}

.booking-summary__meta {
  font-size: 12px;
  color: var(--portal-muted);
}

.booking-summary__list {
  display: grid;
  gap: 10px;
}

.booking-row {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  padding: 12px 14px;
  border-radius: var(--portal-radius-md);
}

.booking-row__main {
  display: grid;
  gap: 4px;
}

.booking-row__title {
  display: flex;
  align-items: center;
  gap: 8px;
}

.booking-row__purpose {
  margin: 0;
  font-size: 13px;
  color: var(--portal-body);
}

.booking-row__meta {
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
  font-size: 12px;
  color: var(--portal-muted);
}

.booking-row__actions {
  display: flex;
  gap: 8px;
}

.booking-detail-dl {
  display: grid;
  gap: 10px;
  margin: 0;
}

.booking-detail-dl dt {
  font-size: 11.5px;
  color: var(--portal-muted);
}

.booking-detail-dl dd {
  margin: 2px 0 0;
  font-size: 14px;
  color: var(--portal-ink);
}

.booking-view__empty,
.booking-view__error {
  padding: 20px;
  border-radius: var(--portal-radius-md);
  border: 1px dashed var(--portal-border-strong);
  background: var(--portal-surface-subtle);
  color: var(--portal-body);
  text-align: center;
  font-size: 13.5px;
}

.booking-view__error {
  border-style: solid;
  border-color: var(--portal-danger-border);
  background: var(--portal-danger-surface);
  color: var(--portal-danger);
}

@media (max-width: 1080px) {
  .calendar-week__grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>
