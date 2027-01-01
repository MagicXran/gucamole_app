<template>
  <section class="case-list-view ui-surface">
    <header class="case-list-view__header">
      <div>
        <h1>算例库</h1>
        <p>沉淀并共享经过验证的标准仿真算例，支持一键转存到个人用户空间复算或从用户空间发布新算例。</p>
      </div>
      <div class="case-list-view__actions">
        <button type="button" class="ui-btn" @click="handleRefresh">刷新</button>
        <button
          type="button"
          class="ui-btn ui-btn--primary"
          data-testid="case-open-publish"
          @click="publishDialogOpen = true"
        >
          从用户空间发布算例
        </button>
      </div>
    </header>

    <div class="case-list-view__toolbar">
      <label class="case-list-view__search">
        <input
          v-model="casesStore.keyword"
          type="search"
          placeholder="按标题、摘要、算例编号筛选"
          aria-label="关键字筛选"
        />
      </label>
    </div>

    <p v-if="casesStore.loading" class="case-list-view__state">加载算例中...</p>
    <p v-else-if="casesStore.errorMessage" class="case-list-view__state case-list-view__state--error">
      {{ casesStore.errorMessage }}
    </p>
    <p v-else-if="casesStore.filteredItems.length === 0" class="case-list-view__state">
      暂无匹配算例，可点击右上角从「用户空间」发布标准算例目录。
    </p>

    <ul v-else class="case-list-view__list">
      <li v-for="item in casesStore.filteredItems" :key="item.id" class="case-list-view__item">
        <div class="case-list-view__meta">
          <h2>{{ item.title }}</h2>
          <p>{{ item.summary || '暂无摘要说明' }}</p>
          <dl class="ui-tabular">
            <div>
              <dt>算例编号</dt>
              <dd><code>{{ item.case_uid }}</code></dd>
            </div>
            <div>
              <dt>包含文件</dt>
              <dd>{{ item.asset_count }} 项</dd>
            </div>
            <div>
              <dt>发布时间</dt>
              <dd>{{ item.published_at || '未发布' }}</dd>
            </div>
          </dl>
        </div>
        <button
          :data-testid="`case-detail-link-${item.id}`"
          type="button"
          class="ui-btn"
          @click="openDetail(item.id)"
        >
          查看详情 →
        </button>
      </li>
    </ul>

    <UiDialog
      :open="publishDialogOpen"
      title="从用户空间发布标准算例"
      subtitle="指定你在「用户空间」内的目录或相对路径，系统将自动打包为只读共享算例供团队复算。"
      test-id="case-publish-dialog"
      @close="publishDialogOpen = false"
    >
      <form id="case-publish-form" class="case-publish-form" @submit.prevent="handlePublish">
        <label class="case-publish-form__field">
          <span>算例标题</span>
          <input
            v-model.trim="publishForm.title"
            required
            maxlength="200"
            data-testid="case-publish-title"
            placeholder="例如：连铸结晶器流场标准算例"
          />
        </label>
        <label class="case-publish-form__field">
          <span>用户空间路径（文件或目录）</span>
          <input
            v-model.trim="publishForm.source_path"
            required
            maxlength="500"
            data-testid="case-publish-path"
            placeholder="例如：Cases/mold_flow 或 Output/demo.vtp"
          />
        </label>
        <label class="case-publish-form__field">
          <span>算例说明</span>
          <textarea
            v-model.trim="publishForm.summary"
            rows="3"
            maxlength="1000"
            data-testid="case-publish-summary"
            placeholder="简述工况边界条件、推荐软件与预期结果"
          />
        </label>
        <p v-if="publishError" class="case-list-view__state case-list-view__state--error">
          {{ publishError }}
        </p>
      </form>
      <template #footer>
        <button type="button" class="ui-btn" @click="publishDialogOpen = false">取消</button>
        <button
          type="submit"
          form="case-publish-form"
          class="ui-btn ui-btn--primary"
          :disabled="publishing"
          data-testid="case-publish-submit"
        >
          {{ publishing ? '打包发布中...' : '确认发布' }}
        </button>
      </template>
    </UiDialog>
  </section>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'

import UiDialog from '@/components/ui/UiDialog.vue'
import { pushToast } from '@/composables/useToast'
import { publishCaseFromWorkspace } from '@/modules/cases/services/api/cases'
import { useCasesStore } from '@/modules/cases/stores/cases'

const casesStore = useCasesStore()
const router = useRouter()

const publishDialogOpen = ref(false)
const publishing = ref(false)
const publishError = ref('')
const publishForm = reactive({
  title: '',
  source_path: '',
  summary: '',
})

async function handleRefresh() {
  await casesStore.loadList(true)
}

async function openDetail(caseId: number) {
  await router.push(`/cases/${caseId}`)
}

async function handlePublish() {
  publishError.value = ''
  publishing.value = true
  try {
    await publishCaseFromWorkspace({
      title: publishForm.title,
      source_path: publishForm.source_path,
      summary: publishForm.summary,
    })
    const publishedTitle = publishForm.title
    publishForm.title = ''
    publishForm.source_path = ''
    publishForm.summary = ''
    publishDialogOpen.value = false
    await casesStore.loadList(true)
    pushToast({
      title: '算例发布成功',
      detail: `「${publishedTitle}」已发布至公共算例库`,
      tone: 'success',
    })
  } catch (error) {
    publishError.value = error instanceof Error ? error.message : '算例发布失败'
  } finally {
    publishing.value = false
  }
}

onMounted(async () => {
  await casesStore.loadList()
})
</script>

<style scoped>
.case-list-view {
  display: grid;
  gap: 18px;
  padding: 22px 24px;
}

.case-list-view__header {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  justify-content: space-between;
  gap: 14px;
}

.case-list-view__header h1 {
  margin: 0;
  font-size: 24px;
  font-weight: 700;
}

.case-list-view__header p {
  margin: 6px 0 0;
  font-size: 13.5px;
  color: var(--portal-muted);
}

.case-list-view__actions {
  display: flex;
  gap: 8px;
}

.case-list-view__search {
  display: block;
  max-width: 340px;
}

.case-list-view__search input {
  width: 100%;
  min-height: 38px;
  padding: 0 12px;
  border: 1px solid var(--portal-border);
  border-radius: var(--portal-radius-md);
  background: var(--portal-surface);
}

.case-list-view__state {
  margin: 0;
  padding: 20px;
  border-radius: var(--portal-radius-md);
  border: 1px dashed var(--portal-border-strong);
  background: var(--portal-surface-subtle);
  color: var(--portal-body);
  font-size: 13.5px;
}

.case-list-view__state--error {
  border-style: solid;
  border-color: var(--portal-danger-border);
  background: var(--portal-danger-surface);
  color: var(--portal-danger);
}

.case-list-view__list {
  display: grid;
  gap: 12px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.case-list-view__item {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 16px;
  padding: 16px 18px;
  border: 1px solid var(--portal-border);
  border-radius: var(--portal-radius-md);
  background: var(--portal-surface-subtle);
}

.case-list-view__meta {
  display: grid;
  gap: 8px;
}

.case-list-view__meta h2,
.case-list-view__meta p,
dl,
dd {
  margin: 0;
}

.case-list-view__meta h2 {
  font-size: 16px;
}

.case-list-view__meta p {
  font-size: 13px;
  color: var(--portal-body);
}

.case-list-view__meta dl {
  display: flex;
  gap: 20px;
  flex-wrap: wrap;
}

.case-list-view__meta dt {
  font-size: 11px;
  color: var(--portal-muted);
}

.case-list-view__meta dd {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--portal-ink);
}

.case-publish-form {
  display: grid;
  gap: 14px;
}

.case-publish-form__field {
  display: grid;
  gap: 6px;
  font-size: 13px;
  font-weight: 600;
}

.case-publish-form__field input,
.case-publish-form__field textarea {
  width: 100%;
  padding: 9px 12px;
  border: 1px solid var(--portal-border);
  border-radius: var(--portal-radius-md);
  background: var(--portal-surface);
}
</style>
