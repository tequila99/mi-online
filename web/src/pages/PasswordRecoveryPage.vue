<script setup lang="ts">
import { computed, shallowRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'

import { authRequest, isEmailNotAllowed } from '@/api/auth'
import PasswordInput from '@/components/PasswordInput.vue'

const route = useRoute()
const router = useRouter()
const { t } = useI18n()
const resetting = computed(() => route.name === 'reset-password')
const token = shallowRef('')
const email = shallowRef('')
const password = shallowRef('')
const confirmation = shallowRef('')
const busy = shallowRef(false)
const sent = shallowRef(false)
const error = shallowRef('')

watch(resetting, () => {
  token.value = ''
  password.value = ''
  confirmation.value = ''
  sent.value = false
  error.value = ''
})

watch(() => route.query.token, (value) => {
  if (!resetting.value || typeof value !== 'string' || !value) return
  token.value = value
  void router.replace({ name: 'reset-password' })
}, { immediate: true })

async function submit(): Promise<void> {
  if (busy.value) return
  error.value = ''
  if (resetting.value && password.value !== confirmation.value) {
    error.value = t('auth.passwordMismatch')
    return
  }
  busy.value = true
  try {
    const response = resetting.value
      ? await authRequest('reset-password', { token: token.value, password: password.value, confirmation: confirmation.value })
      : await authRequest('forgot-password', { email: email.value.trim() })
    if (response.ok) {
      if (resetting.value) await router.replace({ name: 'login', query: { reset: '1' } })
      else sent.value = true
    } else if (await isEmailNotAllowed(response)) {
      error.value = t('auth.notAllowed')
    } else if (response.status === 404 && !resetting.value) {
      error.value = t('auth.emailNotRegistered')
    } else if (response.status === 400 && resetting.value) {
      error.value = t('auth.invalidReset')
    } else if (response.status === 422) {
      error.value = t('auth.invalidInput')
    } else {
      error.value = t('auth.unavailable')
    }
  } catch {
    error.value = t('auth.networkFailed')
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <main class="recovery-page q-pa-md">
    <q-card class="recovery-card">
      <q-card-section>
        <h1 class="text-h5 q-my-none">{{ t(resetting ? 'auth.newPassword' : 'auth.forgotPassword') }}</h1>
      </q-card-section>
      <q-card-section>
        <p v-if="sent" role="status">{{ t('auth.resetEmailSent') }}</p>
        <p v-else-if="resetting && !token" role="alert" class="text-negative">{{ t('auth.invalidReset') }}</p>
        <q-form v-else class="app-form-stack" @submit="submit">
          <p v-if="error" role="alert" class="text-negative">{{ error }}</p>
          <template v-if="resetting">
            <PasswordInput v-model="password" :label="t('auth.newPassword')" :hint="t('auth.passwordHint')" minlength="12" autocomplete="new-password" />
            <PasswordInput v-model="confirmation" :label="t('auth.repeatPassword')" minlength="12" autocomplete="new-password" />
          </template>
          <q-input v-else v-model="email" outlined type="email" :label="t('auth.email')" autocomplete="email" required />
          <q-btn unelevated no-caps type="submit" class="app-action app-mobile-wide" :loading="busy" :label="t(resetting ? 'auth.savePassword' : 'auth.sendResetLink')" />
        </q-form>
        <q-btn flat no-caps class="q-mt-md" :label="t('auth.backToSignIn')" :to="{ name: 'login' }" />
      </q-card-section>
    </q-card>
  </main>
</template>

<style scoped>
.recovery-page {
  display: grid;
  min-height: 100dvh;
  place-items: center;
}
.recovery-card {
  width: min(100%, 28rem);
}
</style>
