<script setup lang="ts">
import { reactive, ref, watch } from 'vue'

import { changePassword, updateProfile } from '@/api/auth'
import DhButton from '@/components/ui/DhButton.vue'
import DhCode from '@/components/ui/DhCode.vue'
import DhField from '@/components/ui/DhField.vue'
import DhIcon from '@/components/ui/DhIcon.vue'
import DhInput from '@/components/ui/DhInput.vue'
import DhStatusBadge from '@/components/ui/DhStatusBadge.vue'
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
      <div>
        <h1>账号设置</h1>
        <p>维护当前登录账号的联系方式与登录密码。</p>
        <p class="dh-account-meta">
          <DhCode>{{ user.profile?.username ?? '—' }}</DhCode>
          <DhStatusBadge v-for="role in user.profile?.roles ?? []" :key="role" tone="info" dot>
            {{ role }}
          </DhStatusBadge>
        </p>
      </div>
    </div>

    <div class="dh-split dh-split--even">
      <section class="card">
        <div class="card-head">
          <h2>账号资料</h2>
        </div>
        <form class="dh-account-form" novalidate @submit.prevent="onSaveProfile">
          <DhField label="用户名" hint="用户名不可修改。">
            <template #default="{ id, describedBy }">
              <DhInput
                :id="id"
                :aria-describedby="describedBy"
                :model-value="user.profile?.username ?? ''"
                disabled
              />
            </template>
          </DhField>
          <DhField label="显示名">
            <template #default="{ id }">
              <DhInput
                :id="id"
                v-model="profileForm.display_name"
                maxlength="64"
                placeholder="用于界面展示"
              />
            </template>
          </DhField>
          <DhField label="邮箱">
            <template #default="{ id }">
              <DhInput
                :id="id"
                v-model="profileForm.email"
                type="email"
                maxlength="128"
                placeholder="name@example.com"
              />
            </template>
          </DhField>
          <DhField label="手机号">
            <template #default="{ id }">
              <DhInput
                :id="id"
                v-model="profileForm.phone"
                maxlength="32"
                placeholder="联系方式 / 手机号"
              />
            </template>
          </DhField>

          <div v-if="profileError" class="dh-banner dh-banner--danger" role="alert">
            <DhIcon name="alert" :size="16" />
            <div class="dh-banner__body">{{ profileError }}</div>
          </div>

          <div class="dh-account-actions">
            <DhButton type="submit" variant="primary" :loading="savingProfile">保存资料</DhButton>
          </div>
        </form>
      </section>

      <section class="card">
        <div class="card-head">
          <h2>修改密码</h2>
        </div>
        <form class="dh-account-form" novalidate @submit.prevent="onChangePassword">
          <DhField label="原密码">
            <template #default="{ id }">
              <DhInput
                :id="id"
                v-model="pwdForm.old_password"
                type="password"
                autocomplete="current-password"
              />
            </template>
          </DhField>
          <DhField label="新密码" hint="至少 10 位，且同时包含字母和数字。">
            <template #default="{ id, describedBy }">
              <DhInput
                :id="id"
                :aria-describedby="describedBy"
                v-model="pwdForm.new_password"
                type="password"
                autocomplete="new-password"
              />
            </template>
          </DhField>
          <DhField label="确认新密码">
            <template #default="{ id }">
              <DhInput
                :id="id"
                v-model="pwdForm.confirm"
                type="password"
                autocomplete="new-password"
              />
            </template>
          </DhField>

          <div v-if="pwdError" class="dh-banner dh-banner--danger" role="alert">
            <DhIcon name="alert" :size="16" />
            <div class="dh-banner__body">{{ pwdError }}</div>
          </div>

          <div class="dh-account-actions">
            <DhButton type="submit" variant="primary" :loading="savingPwd">修改密码</DhButton>
          </div>
        </form>
      </section>
    </div>
  </div>
</template>

<style scoped>
.dh-account-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  margin-top: var(--dh-space-2);
}

.dh-account-form {
  display: flex;
  flex-direction: column;
  gap: var(--dh-space-4);
}

.dh-account-actions {
  display: flex;
  justify-content: flex-end;
  padding-top: var(--dh-space-1);
}
</style>
