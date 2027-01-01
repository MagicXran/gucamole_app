<template>
  <section class="category-cards" aria-label="选择上传应用类别">
    <button
      v-for="card in cards"
      :key="card.category"
      type="button"
      class="upload-card"
      :class="`upload-card--${card.accent}`"
      :data-testid="`upload-card-${card.category}`"
      @click="emit('select', card.category)"
    >
      <span class="upload-card__badge">{{ card.badge }}</span>
      <h3>{{ card.title }}</h3>
      <p>{{ card.description }}</p>
      <span class="upload-card__formats">{{ card.formats }}</span>
      <span class="upload-card__cta">点击上传 / 申报 →</span>
    </button>
  </section>
</template>

<script setup lang="ts">
import type { BusinessCategory } from '@/modules/apps/types'

const emit = defineEmits<{
  select: [category: BusinessCategory]
}>()

const cards: Array<{
  category: BusinessCategory
  badge: string
  title: string
  description: string
  formats: string
  accent: string
}> = [
  {
    category: 'simulation_resource',
    badge: '资源纳管',
    title: '仿真资源',
    description: '申报既有远程求解工作站实例或大型独立 B/S 仿真集群入口，过审后汇入「仿真资源」统一调度。',
    formats: '远程 RDP/VNC/SSH 实例 · 大型 B/S 集群',
    accent: 'resource',
  },
  {
    category: 'simulation_app',
    badge: '专业应用',
    title: '仿真 App',
    description: '上传面向工艺或工程场景的自研仿真应用与第三方系统，支持 L1 轻量打开与 L2 SDK 任务全周期管控。',
    formats: 'H5 静态包 · 独立 B/S · Windows .exe · Linux 程序',
    accent: 'app',
  },
  {
    category: 'compute_tool',
    badge: '辅助工具',
    title: '仿真计算工具',
    description: '上传物性换算、网格转换、曲线拟合或参数生成器等轻量化工程工具，即点即用。',
    formats: 'H5 静态包 · 独立 B/S · Windows .exe · Linux 程序',
    accent: 'tool',
  },
]
</script>

<style scoped>
.category-cards {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 14px;
}

@media (max-width: 900px) {
  .category-cards {
    grid-template-columns: 1fr;
  }
}

.upload-card {
  display: grid;
  align-content: start;
  gap: 10px;
  padding: 20px;
  border: 1px solid var(--portal-border);
  border-top: 3px solid var(--portal-primary);
  border-radius: var(--portal-radius-lg);
  background: var(--portal-surface);
  color: var(--portal-ink);
  text-align: left;
  cursor: pointer;
  transition: transform 0.16s ease, box-shadow 0.16s ease, border-color 0.16s ease;
}

.upload-card--app {
  border-top-color: #0e7490;
}

.upload-card--tool {
  border-top-color: #475569;
}

.upload-card:hover {
  transform: translateY(-2px);
  border-color: var(--portal-primary-border);
  box-shadow: var(--portal-shadow-soft);
}

.upload-card__badge {
  width: fit-content;
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--portal-primary-soft);
  color: var(--portal-primary);
  font-size: 11px;
  font-weight: 700;
}

.upload-card h3 {
  margin: 0;
  font-size: 17px;
  font-weight: 700;
}

.upload-card p {
  margin: 0;
  font-size: 13px;
  line-height: 1.55;
  color: var(--portal-body);
}

.upload-card__formats {
  font-size: 11.5px;
  color: var(--portal-muted);
}

.upload-card__cta {
  margin-top: 4px;
  font-size: 13px;
  font-weight: 600;
  color: var(--portal-primary);
}
</style>
