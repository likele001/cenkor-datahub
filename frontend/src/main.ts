import { createPinia } from 'pinia'
import { createApp } from 'vue'
import * as VueRuntime from 'vue'

import App from '@/App.vue'
import { permissionDirective } from '@/directives/permission'
import router from '@/router'
import '@/styles/main.css'

// 供闭源扩展 plugin.js 复用宿主 Vue（09 篇第 7 节：Vue 外部化为 window.Vue）
;(window as unknown as { Vue?: typeof VueRuntime }).Vue = VueRuntime

const app = createApp(App)
app.use(createPinia())
app.use(router)
app.directive('permission', permissionDirective)
app.mount('#app')

// 任意接口返回 401 时统一回登录页（Token 失效 / 被吊销）
window.addEventListener('datahub:unauthorized', () => {
  const current = router.currentRoute.value
  if (current.name === 'login') return
  router.replace({ name: 'login', query: { redirect: current.fullPath } })
})
