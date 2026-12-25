<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { fetchHealth } from '@/api/health'
import { ApiFailure } from '@/api/http'
import DhIcon from '@/components/ui/DhIcon.vue'
import { useUserStore } from '@/stores/user'

const user = useUserStore()
const router = useRouter()
const route = useRoute()

const username = ref('')
const password = ref('')
const showPassword = ref(false)
const errorMessage = ref('')
const submitting = ref(false)
const version = ref('0.1.0')
const env = ref('')

async function onSubmit(): Promise<void> {
  if (!username.value.trim() || !password.value) {
    errorMessage.value = '请输入用户名与密码'
    return
  }
  errorMessage.value = ''
  submitting.value = true
  try {
    await user.login(username.value.trim(), password.value)
    const redirect = typeof route.query.redirect === 'string' ? route.query.redirect : '/'
    await router.replace(redirect)
  } catch (error) {
    errorMessage.value = error instanceof ApiFailure ? error.message : '登录失败，请稍后重试'
  } finally {
    submitting.value = false
  }
}

onMounted(async () => {
  try {
    const health = await fetchHealth()
    version.value = health.version
    env.value = health.env
  } catch {
    // 健康接口失败不阻塞登录
  }
})
</script>

<template>
  <div class="dh-login">
    <section class="dh-login__brand" aria-hidden="true">
      <div class="dh-login__grid"></div>
      <div class="dh-login__glow"></div>
      <svg
        class="dh-login__wave"
        viewBox="0 0 600 240"
        preserveAspectRatio="none"
        focusable="false"
      >
        <polyline
          points="0,190 70,170 140,178 210,140 280,150 350,112 420,96 490,110 560,70 600,58"
          fill="none"
          stroke="currentColor"
          stroke-width="2"
          stroke-linejoin="round"
          stroke-linecap="round"
        />
        <polyline
          points="0,212 70,200 140,204 210,182 280,188 350,160 420,150 490,158 560,128 600,120"
          fill="none"
          stroke="currentColor"
          stroke-width="1.5"
          stroke-linejoin="round"
          stroke-linecap="round"
          opacity="0.45"
        />
      </svg>

      <div class="dh-login__brand-top">
        <span class="brand-mark large">DH</span>
        <div class="dh-login__wordmark">
          <strong>Cenkor DataHub</strong>
          <span>制造业私有化数据中台</span>
        </div>
      </div>

      <div class="dh-login__pitch">
        <p class="dh-login__eyebrow">Calm Precision · 精密控制台</p>
        <p class="dh-login__tagline">让每一份制造数据，实时、可信、可追溯。</p>
        <ul class="dh-login__points">
          <li>
            <DhIcon name="activity" :size="18" />
            <div>
              <strong>实时 CDC 秒级入库</strong>
              <span>MySQL / PostgreSQL 变更捕获，ODS → ADS 端到端可观测</span>
            </div>
          </li>
          <li>
            <DhIcon name="gauge" :size="18" />
            <div>
              <strong>指标语义层与血缘</strong>
              <span>指标定义、资产目录、血缘追踪一处治理</span>
            </div>
          </li>
          <li>
            <DhIcon name="lock" :size="18" />
            <div>
              <strong>私有化离线部署</strong>
              <span>全栈本地化部署，凭据与密钥由后端统一加密管理</span>
            </div>
          </li>
        </ul>
      </div>

      <div class="dh-login__foot">
        v{{ version }}<template v-if="env"> · {{ env }}</template>
      </div>
    </section>

    <section class="dh-login__panel">
      <form class="dh-login__form" novalidate @submit.prevent="onSubmit">
        <div class="dh-login__mobile-brand" aria-hidden="true">
          <span class="brand-mark">DH</span>
          <strong>Cenkor DataHub</strong>
        </div>
        <header class="dh-login__head">
          <h1>登录控制台</h1>
          <p>使用您的 DataHub 账号继续</p>
        </header>

        <div v-if="errorMessage" class="dh-login__error" role="alert">
          <DhIcon name="alert" :size="16" />
          <span>{{ errorMessage }}</span>
        </div>

        <div class="dh-field">
          <label for="login-username">用户名</label>
          <div class="dh-input-wrap">
            <DhIcon name="user" :size="16" class="dh-input-wrap__icon" />
            <input
              id="login-username"
              v-model="username"
              class="dh-input dh-input--icon"
              type="text"
              name="username"
              autocomplete="username"
              placeholder="请输入用户名"
              autofocus
            />
          </div>
        </div>

        <div class="dh-field">
          <label for="login-password">密码</label>
          <div class="dh-input-wrap">
            <DhIcon name="lock" :size="16" class="dh-input-wrap__icon" />
            <input
              id="login-password"
              v-model="password"
              class="dh-input dh-input--icon dh-input--with-action"
              :type="showPassword ? 'text' : 'password'"
              name="password"
              autocomplete="current-password"
              placeholder="请输入密码"
            />
            <button
              class="dh-input-wrap__action"
              type="button"
              :aria-label="showPassword ? '隐藏密码' : '显示密码'"
              :aria-pressed="showPassword"
              :title="showPassword ? '隐藏密码' : '显示密码'"
              @click="showPassword = !showPassword"
            >
              <DhIcon :name="showPassword ? 'eye-off' : 'eye'" :size="16" />
            </button>
          </div>
        </div>

        <button
          class="btn primary block dh-login__submit"
          type="submit"
          :disabled="submitting"
          :aria-busy="submitting"
        >
          <span v-if="submitting" class="dh-spinner" aria-hidden="true"></span>
          {{ submitting ? '登录中…' : '登录' }}
        </button>

        <p class="dh-login__hint">
          <DhIcon name="info" :size="14" />
          <span>Token 有效期 720 分钟；凭据与密钥由后端统一加密管理。</span>
        </p>
      </form>
    </section>
  </div>
</template>
