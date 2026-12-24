<script setup lang="ts">
import { reactive, ref, watch } from 'vue'

import { changePassword, updateProfile } from '@/api/auth'
import { notify } from '@/stores/notify'
import { useUserStore } from '@/stores/user'

const user = useUserStore()

const profileForm = reactive({ display_name: '', email: '', phone: '' })
const savingProfile = ref(false)
const profileError = ref('')

watch(
  () => user.profile,
  (p) => {
    if (!p) return
    profileForm.display_name = p.display_name ?? ''
    profileForm.email = p.email ?? ''
    profileForm.phone = p.phone ?? ''
  },
  { immediate: true }
)

async function onSaveProfile(): Promise<void> {
  profileError.value = ''
  savingProfile.value = true
  try {
    const updated = await updateProfile({
      display_name: profileForm.display_name.trim(),
      email: profileForm.email.trim(),
      phone: profileForm.phone.trim()
    })
    user.applyProfile(updated)
    notify('success', '账号资料已保存')
  } catch (err) {
    profileError.value = err instanceof Error ? err.message : '保存失败'
  } finally {
    savingProfile.value = false
  }
}

const pwdForm = reactive({ old_password: '', new_password: '', confirm: '' })
const savingPwd = ref(false)
const pwdError = ref('')

async function onChangePassword(): Promise<void> {
  pwdError.value = ''
  if (!pwdForm.old_password) {
    pwdError.value = '请输入原密码'
    return
  }
  if (pwdForm.new_password.length < 10) {
    pwdError.value = '新密码至少 10 位'
    return
  }
  if (!/[A-Za-z]/.test(pwdForm.new_password) || !/\d/.test(pwdForm.new_password)) {
    pwdError.value = '新密码需同时包含字母和数字'
    return
  }
  if (pwdForm.new_password !== pwdForm.confirm) {
    pwdError.value = '两次输入的新密码不一致'
    return
  }
  savingPwd.value = true
  try {
    await changePassword(pwdForm.old_password, pwdForm.new_password)
    pwdForm.old_password = ''
    pwdForm.new_password = ''
    pwdForm.confirm = ''
    notify('success', '密码已修改')
  } catch (err) {
    pwdError.value = err instanceof Error ? err.message : '修改失败'
  } finally {
    savingPwd.value = false
  }
}
</script>

<template>
  <div class="page">
    <div class="page-head">
      <h1>账号设置</h1>
      <p class="muted">维护当前登录账号的联系方式与登录密码。</p>
    </div>

    <div class="account-grid">
      <section class="card">
        <div class="card-head">
          <h2>账号资料</h2>
        </div>
        <form class="form" @submit.prevent="onSaveProfile">
          <div class="field">
            <label>用户名</label>
            <input :value="user.profile?.username ?? ''" disabled />
            <p class="hint">用户名不可修改。</p>
          </div>
          <div class="field">
            <label>显示名</label>
            <input v-model="profileForm.display_name" maxlength="64" placeholder="用于界面展示" />
          </div>
          <div class="field">
            <label>邮箱</label>
            <input v-model="profileForm.email" type="email" maxlength="128" placeholder="name@example.com" />
          </div>
          <div class="field">
            <label>手机号</label>
            <input v-model="profileForm.phone" maxlength="32" placeholder="联系方式 / 手机号" />
          </div>
          <p v-if="profileError" class="form-error">{{ profileError }}</p>
          <div class="form-actions">
            <button class="btn primary" type="submit" :disabled="savingProfile">
              {{ savingProfile ? '保存中…' : '保存资料' }}
            </button>
          </div>
        </form>
      </section>

      <section class="card">
        <div class="card-head">
          <h2>修改密码</h2>
        </div>
        <form class="form" @submit.prevent="onChangePassword">
          <div class="field">
            <label>原密码</label>
            <input v-model="pwdForm.old_password" type="password" autocomplete="current-password" />
          </div>
          <div class="field">
            <label>新密码</label>
            <input v-model="pwdForm.new_password" type="password" autocomplete="new-password" />
            <p class="hint">至少 10 位，且同时包含字母和数字。</p>
          </div>
          <div class="field">
            <label>确认新密码</label>
            <input v-model="pwdForm.confirm" type="password" autocomplete="new-password" />
          </div>
          <p v-if="pwdError" class="form-error">{{ pwdError }}</p>
          <div class="form-actions">
            <button class="btn primary" type="submit" :disabled="savingPwd">
              {{ savingPwd ? '提交中…' : '修改密码' }}
            </button>
          </div>
        </form>
      </section>
    </div>
  </div>
</template>

<style scoped>
.page-head h1 {
  margin: 0 0 4px;
  font-size: 20px;
}

.page-head p {
  margin: 0;
  font-size: 13px;
}

.account-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(320px, 1fr));
  gap: 16px;
  align-items: start;
}

.card-head h2 {
  margin: 0;
  font-size: 15px;
}

.form {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.field input:disabled {
  background: #f5f5f5;
  color: var(--text-muted);
}

.hint {
  margin: 0;
  font-size: 12px;
  color: var(--text-muted);
}

.form-actions {
  display: flex;
  justify-content: flex-end;
}
</style>
