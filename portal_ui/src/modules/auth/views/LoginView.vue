<template>
  <main class="login-page">
    <section class="login-card" aria-labelledby="login-title">
      <div class="login-card__eyebrow">南钢 · 仿真计算门户</div>
      <h1 id="login-title" class="login-card__title">RemoteApp 门户</h1>
      <p class="login-card__subtitle">请登录以访问远程应用与个人用户空间</p>

      <form class="login-form" data-testid="login-form" @submit.prevent="handleSubmit">
        <label class="login-form__field">
          <span>用户名</span>
          <input
            v-model.trim="username"
            type="text"
            name="username"
            autocomplete="username"
            required
            autofocus
            data-testid="login-username"
            placeholder="请输入用户名"
          />
        </label>

        <label class="login-form__field">
          <span>密码</span>
          <input
            v-model="password"
            type="password"
            name="password"
            autocomplete="current-password"
            required
            data-testid="login-password"
            placeholder="请输入密码"
          />
        </label>

        <p v-if="errorMessage" class="login-form__error" role="alert" data-testid="login-error">
          {{ errorMessage }}
        </p>

        <button
          type="submit"
          class="login-form__submit"
          :disabled="submitting"
          data-testid="login-submit"
        >
          {{ submitting ? '登录中...' : '登录' }}
        </button>
      </form>
    </section>
  </main>
</template>

<script setup lang="ts">
import axios from 'axios'
import { onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { PORTAL_TOKEN_KEY, PORTAL_USER_KEY } from '@/constants/auth'
import http from '@/services/http'
import { useNavigationStore } from '@/stores/navigation'
import { useSessionStore } from '@/stores/session'

type LoginApiResponse = {
  token: string
  user_id: number
  username: string
  display_name: string
  is_admin?: boolean
}

const route = useRoute()
const router = useRouter()
const sessionStore = useSessionStore()
const navigationStore = useNavigationStore()

const username = ref('')
const password = ref('')
const submitting = ref(false)
const errorMessage = ref('')

function resolvePostLoginPath(): string {
  const redirect = typeof route.query.redirect === 'string' ? route.query.redirect.trim() : ''
  if (redirect.startsWith('/') && !redirect.startsWith('//') && redirect !== '/login') {
    return redirect
  }
  return navigationStore.defaultPath || '/compute/commercial'
}

onMounted(async () => {
  if (sessionStore.authenticated) {
    await router.replace(resolvePostLoginPath())
  }
})

async function handleSubmit() {
  errorMessage.value = ''
  if (!username.value || !password.value) {
    errorMessage.value = '请输入用户名和密码'
    return
  }

  submitting.value = true
  try {
    const response = await http.post<LoginApiResponse>('/api/auth/login', {
      username: username.value,
      password: password.value,
    })
    const data = response.data
    localStorage.setItem(PORTAL_TOKEN_KEY, data.token)
    localStorage.setItem(
      PORTAL_USER_KEY,
      JSON.stringify({
        user_id: data.user_id,
        username: data.username,
        display_name: data.display_name,
        is_admin: Boolean(data.is_admin),
      }),
    )

    await sessionStore.bootstrap()
    if (!sessionStore.authenticated) {
      throw new Error(sessionStore.bootstrapError || '会话初始化失败，请重试')
    }

    await router.replace(resolvePostLoginPath())
  } catch (error) {
    if (axios.isAxiosError(error)) {
      const detail = error.response?.data?.detail
      errorMessage.value = typeof detail === 'string' && detail.trim() ? detail : '登录失败'
    } else if (error && typeof error === 'object' && 'response' in error) {
      const detail = (error as { response?: { data?: { detail?: string } } }).response?.data?.detail
      errorMessage.value = typeof detail === 'string' && detail.trim() ? detail : '登录失败'
    } else {
      errorMessage.value = error instanceof Error ? error.message : '登录失败'
    }
  } finally {
    submitting.value = false
  }
}
</script>

<style scoped>
.login-page {
  min-height: 100vh;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
  background: radial-gradient(circle at top, #f0f4ff 0%, #f7f8fa 55%, #eef1f6 100%);
}

.login-card {
  width: min(420px, 100%);
  padding: 36px 32px;
  border-radius: 24px;
  background: var(--portal-color-surface, #ffffff);
  border: 1px solid var(--portal-color-border, #dee1e6);
  box-shadow: 0 20px 50px rgba(10, 11, 13, 0.08);
}

.login-card__eyebrow {
  font-size: 12px;
  font-weight: 600;
  letter-spacing: 0.12em;
  color: var(--portal-color-primary, #0052ff);
  margin-bottom: 8px;
}

.login-card__title {
  margin: 0;
  font-size: 28px;
  font-weight: 600;
  color: var(--portal-color-ink, #0a0b0d);
}

.login-card__subtitle {
  margin: 8px 0 24px;
  font-size: 14px;
  color: var(--portal-color-body, #5b616e);
}

.login-form {
  display: grid;
  gap: 16px;
}

.login-form__field {
  display: grid;
  gap: 6px;
  font-size: 14px;
  font-weight: 500;
  color: var(--portal-color-ink, #0a0b0d);
}

.login-form__field input {
  height: 46px;
  padding: 0 14px;
  border-radius: 12px;
  border: 1px solid var(--portal-color-border, #dee1e6);
  background: #ffffff;
  color: var(--portal-color-ink, #0a0b0d);
  font-size: 15px;
  outline: none;
  transition: border-color 0.16s ease, box-shadow 0.16s ease;
}

.login-form__field input:focus {
  border-color: var(--portal-color-primary, #0052ff);
  box-shadow: 0 0 0 3px rgba(0, 82, 255, 0.14);
}

.login-form__error {
  margin: 0;
  padding: 10px 12px;
  border-radius: 10px;
  background: rgba(207, 32, 47, 0.08);
  color: #cf202f;
  font-size: 13px;
}

.login-form__submit {
  height: 46px;
  border: none;
  border-radius: 999px;
  background: var(--portal-color-primary, #0052ff);
  color: #ffffff;
  font-size: 15px;
  font-weight: 600;
  cursor: pointer;
  transition: background 0.16s ease;
}

.login-form__submit:hover:not(:disabled) {
  background: #003ecc;
}

.login-form__submit:disabled {
  background: #a8b8cc;
  cursor: not-allowed;
}
</style>
