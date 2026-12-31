<template>
  <main class="login-page">
    <section class="login-card" aria-labelledby="login-title">
      <div class="login-card__brand">
        <span class="login-card__mark" aria-hidden="true">NG</span>
        <div>
          <div class="login-card__eyebrow">南京钢铁 · 仿真计算平台</div>
          <h1 id="login-title" class="login-card__title">远程仿真工作台登录</h1>
        </div>
      </div>
      <p class="login-card__subtitle">使用内网门户账号登录以访问远程 CAE/CAD 应用与个人用户空间</p>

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
          class="ui-btn ui-btn--primary login-form__submit"
          :disabled="submitting"
          data-testid="login-submit"
        >
          {{ submitting ? '正在验证登录...' : '登录工作台' }}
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
  return navigationStore.defaultPath || '/compute'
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
  display: grid;
  place-items: center;
  padding: 24px;
  background: var(--portal-bg);
}

.login-card {
  width: min(420px, 100%);
  padding: 32px 30px;
  border-radius: var(--portal-radius-xl);
  background: var(--portal-surface);
  border: 1px solid var(--portal-border);
  box-shadow: var(--portal-shadow-soft);
}

.login-card__brand {
  display: flex;
  align-items: center;
  gap: 12px;
}

.login-card__mark {
  display: grid;
  place-items: center;
  width: 42px;
  height: 42px;
  border-radius: var(--portal-radius-md);
  background: var(--portal-primary);
  color: #ffffff;
  font-size: 15px;
  font-weight: 800;
  letter-spacing: 0.04em;
}

.login-card__eyebrow {
  font-size: 12px;
  font-weight: 700;
  letter-spacing: 0.06em;
  color: var(--portal-primary);
}

.login-card__title {
  margin: 2px 0 0;
  font-size: 21px;
  font-weight: 700;
  color: var(--portal-ink);
}

.login-card__subtitle {
  margin: 14px 0 22px;
  font-size: 13.5px;
  color: var(--portal-muted);
}

.login-form {
  display: grid;
  gap: 14px;
}

.login-form__field {
  display: grid;
  gap: 6px;
  font-size: 13px;
  font-weight: 600;
  color: var(--portal-ink);
}

.login-form__field input {
  height: 42px;
  padding: 0 12px;
  border-radius: var(--portal-radius-md);
  border: 1px solid var(--portal-border);
  background: var(--portal-surface);
  color: var(--portal-ink);
  font-size: 14px;
  transition: border-color 0.16s ease, box-shadow 0.16s ease;
}

.login-form__field input:focus {
  outline: none;
  border-color: var(--portal-primary);
  box-shadow: 0 0 0 3px var(--portal-primary-soft);
}

.login-form__error {
  margin: 0;
  padding: 10px 12px;
  border-radius: var(--portal-radius-md);
  border: 1px solid var(--portal-danger-border);
  background: var(--portal-danger-surface);
  color: var(--portal-danger);
  font-size: 13px;
}

.login-form__submit {
  width: 100%;
  min-height: 42px;
  margin-top: 4px;
  font-size: 14px;
}
</style>
