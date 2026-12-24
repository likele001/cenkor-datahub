import { computed, ref } from 'vue'
import { defineStore } from 'pinia'

import { fetchMe, login as loginApi, logout as logoutApi, type Profile } from '@/api/auth'
import { TOKEN_KEY } from '@/api/http'

export const useUserStore = defineStore('user', () => {
  const token = ref(localStorage.getItem(TOKEN_KEY) ?? '')
  const profile = ref<Profile | null>(null)
  const loading = ref(false)

  const isLoggedIn = computed(() => Boolean(token.value))
  const displayName = computed(() => profile.value?.display_name || profile.value?.username || '')

  function has(code: string): boolean {
    if (!profile.value) return false
    return profile.value.permissions.includes(code)
  }

  function setToken(value: string): void {
    token.value = value
    if (value) localStorage.setItem(TOKEN_KEY, value)
    else localStorage.removeItem(TOKEN_KEY)
  }

  function applyProfile(value: Profile): void {
    profile.value = value
  }

  async function login(username: string, password: string): Promise<void> {
    loading.value = true
    try {
      const result = await loginApi(username, password)
      setToken(result.access_token)
      await fetchProfile()
    } finally {
      loading.value = false
    }
  }

  async function fetchProfile(): Promise<void> {
    if (!token.value) return
    profile.value = await fetchMe()
  }

  async function logout(): Promise<void> {
    try {
      if (token.value) await logoutApi()
    } catch {
      // 登出接口失败不阻塞本地清理
    } finally {
      clear()
    }
  }

  function clear(): void {
    setToken('')
    profile.value = null
  }

  return { token, profile, loading, isLoggedIn, displayName, has, login, fetchProfile, applyProfile, logout, clear }
})
