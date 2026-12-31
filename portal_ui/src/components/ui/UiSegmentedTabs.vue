<template>
  <div
    class="ui-tabs"
    role="tablist"
    :aria-label="ariaLabel"
    @keydown="handleKeydown"
  >
    <button
      v-for="item in items"
      :key="item.value"
      type="button"
      role="tab"
      class="ui-tabs__tab"
      :aria-selected="modelValue === item.value ? 'true' : 'false'"
      :tabindex="modelValue === item.value ? 0 : -1"
      :data-testid="`${testIdPrefix}-${item.value}`"
      @click="$emit('update:modelValue', item.value)"
    >
      <span class="ui-tabs__label">{{ item.label }}</span>
      <span v-if="item.count !== undefined" class="ui-tabs__count ui-tabular">{{ item.count }}</span>
    </button>
  </div>
</template>

<script setup lang="ts">
export interface TabItem {
  value: string
  label: string
  count?: number
}

const props = withDefaults(
  defineProps<{
    modelValue: string
    items: TabItem[]
    ariaLabel?: string
    testIdPrefix?: string
  }>(),
  {
    ariaLabel: '分页切换',
    testIdPrefix: 'ui-tab',
  },
)

const emit = defineEmits<{
  'update:modelValue': [value: string]
}>()

function handleKeydown(event: KeyboardEvent) {
  if (!props.items.length) return
  const currentIndex = props.items.findIndex((item) => item.value === props.modelValue)
  if (currentIndex < 0) return

  let nextIndex = currentIndex
  if (event.key === 'ArrowRight') {
    nextIndex = (currentIndex + 1) % props.items.length
  } else if (event.key === 'ArrowLeft') {
    nextIndex = (currentIndex - 1 + props.items.length) % props.items.length
  } else if (event.key === 'Home') {
    nextIndex = 0
  } else if (event.key === 'End') {
    nextIndex = props.items.length - 1
  } else {
    return
  }

  event.preventDefault()
  const target = props.items[nextIndex]
  if (target) {
    emit('update:modelValue', target.value)
  }
}
</script>

<style scoped>
.ui-tabs {
  display: flex;
  align-items: center;
  gap: 4px;
  overflow-x: auto;
  scrollbar-width: none;
  border-bottom: 1px solid var(--portal-border);
}

.ui-tabs::-webkit-scrollbar {
  display: none;
}

.ui-tabs__tab {
  position: relative;
  flex: none;
  display: inline-flex;
  align-items: center;
  gap: 7px;
  min-height: 40px;
  padding: 0 14px;
  border: none;
  background: transparent;
  color: var(--portal-muted);
  font-size: 14px;
  font-weight: 600;
  cursor: pointer;
  transition: color 0.16s ease, background-color 0.16s ease;
}

.ui-tabs__tab:hover {
  color: var(--portal-ink);
  background: var(--portal-surface-subtle);
}

/* Modern Web Guidance: 使用下边框几何形状 + 颜色双重表达选中态（WCAG 1.4.1 & Forced Colors 安全） */
.ui-tabs__tab[aria-selected='true'] {
  color: var(--portal-primary);
}

.ui-tabs__tab[aria-selected='true']::after {
  content: '';
  position: absolute;
  inset: auto 8px 0;
  border-block-end: 2.5px solid var(--portal-primary);
}

.ui-tabs__count {
  display: inline-grid;
  place-items: center;
  min-width: 20px;
  height: 20px;
  padding: 0 6px;
  border-radius: 999px;
  background: var(--portal-surface-soft);
  color: var(--portal-body);
  font-size: 11px;
  font-weight: 700;
}

.ui-tabs__tab[aria-selected='true'] .ui-tabs__count {
  background: var(--portal-primary-soft);
  color: var(--portal-primary);
}
</style>
