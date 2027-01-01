<template>
  <label class="filter-bar">
    <span class="filter-bar__label">搜索</span>
    <input
      :value="modelValue"
      type="search"
      class="filter-bar__input"
      placeholder="按软件名称快速筛选..."
      @input="$emit('update:modelValue', ($event.target as HTMLInputElement).value)"
    />
  </label>
</template>

<script setup lang="ts">
defineProps<{
  modelValue: string
}>()

defineEmits<{
  'update:modelValue': [value: string]
}>()
</script>

<style scoped>
.filter-bar {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  margin: 0;
  color: var(--portal-muted);
  font-size: 13px;
}

.filter-bar__label {
  white-space: nowrap;
  flex-shrink: 0;
  font-weight: 600;
}

.filter-bar__input {
  width: min(320px, 100%);
  min-height: 36px;
  padding: 0 12px;
  border: 1px solid var(--portal-border);
  border-radius: var(--portal-radius-md);
  background: var(--portal-surface-subtle);
  color: var(--portal-ink);
  font-size: 13px;
  transition: border-color 0.16s ease, background-color 0.16s ease, box-shadow 0.16s ease;
}

.filter-bar__input:focus {
  outline: none;
  border-color: var(--portal-primary);
  background: var(--portal-surface);
  box-shadow: 0 0 0 3px var(--portal-primary-soft);
}
</style>
