import { ref, watch } from 'vue'
import { defineStore } from 'pinia'

export type ThemeMode = 'light' | 'dark'

const SIDEBAR_KEY = 'datahub.ui.sidebar'
const THEME_KEY = 'datahub.ui.theme'

function readStorage(key: string): string | null {
  try {
    return localStorage.getItem(key)
  } catch {
    return null
  }
}

function writeStorage(key: string, value: string): void {
  try {
    localStorage.setItem(key, value)
  } catch {
    // 隐私模式或存储被禁用时忽略持久化失败
  }
}

function readTheme(): ThemeMode {
  const saved = readStorage(THEME_KEY)
  if (saved === 'dark' || saved === 'light') return saved
  // 首次访问跟随系统偏好；之后以用户切换后的值为准
  if (typeof window.matchMedia === 'function') {
    return window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'
  }
  return 'light'
}

function applyTheme(theme: ThemeMode): void {
  if (typeof document === 'undefined') return
  document.documentElement.dataset.theme = theme
}

export const useUiStore = defineStore('ui', () => {
  const sidebarCollapsed = ref(readStorage(SIDEBAR_KEY) === 'collapsed')
  const mobileNavOpen = ref(false)
  const theme = ref<ThemeMode>(readTheme())

  applyTheme(theme.value)

  watch(
    sidebarCollapsed,
    (value) => writeStorage(SIDEBAR_KEY, value ? 'collapsed' : 'expanded')
  )

  watch(theme, (value) => {
    applyTheme(value)
    writeStorage(THEME_KEY, value)
  })

  function toggleSidebar(): void {
    sidebarCollapsed.value = !sidebarCollapsed.value
  }

  function openMobileNav(): void {
    mobileNavOpen.value = true
  }

  function closeMobileNav(): void {
    mobileNavOpen.value = false
  }

  function toggleTheme(): void {
    theme.value = theme.value === 'dark' ? 'light' : 'dark'
  }

  return {
    sidebarCollapsed,
    mobileNavOpen,
    theme,
    toggleSidebar,
    openMobileNav,
    closeMobileNav,
    toggleTheme
  }
})
