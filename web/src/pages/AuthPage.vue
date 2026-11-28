<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'

import { authRequest, isEmailNotAllowed } from '@/api/auth'
import PasswordInput from '@/components/PasswordInput.vue'
import { useAuthStore } from '@/stores/auth'

const { t } = useI18n()

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const registering = ref(false)
const confirming = ref(route.name === 'confirm')
const busy = ref(false)
const email = ref('')
const password = ref('')
const notice = ref(route.query.reset === '1' ? t('auth.passwordChanged') : '')
const error = ref('')
const title = computed(() => {
  if (confirming.value) return t('auth.confirming')
  return registering.value ? t('auth.register') : t('auth.loginTitle')
})

onMounted(async () => {
  if (!confirming.value) return
  const token = route.query.token
  await router.replace({ name: 'login' })
  try {
    const response = typeof token === 'string' && await authRequest('confirm', { token })
    if (response && response.ok) {
      notice.value = t('auth.confirmed')
    } else {
      error.value = t('auth.invalidLink')
    }
  } catch {
    error.value = t('auth.confirmFailed')
  } finally {
    confirming.value = false
  }
})

function toggleMode(): void {
  registering.value = !registering.value
  error.value = ''
  notice.value = ''
  password.value = ''
}

async function submit(): Promise<void> {
  if (busy.value) return
  busy.value = true
  error.value = ''
  notice.value = ''
  try {
    const response = await authRequest(registering.value ? 'register' : 'login', {
      email: email.value.trim(),
      password: password.value,
    })
    if (response.ok && registering.value) {
      toggleMode()
      notice.value = t('auth.checkEmail')
    } else if (response.ok) {
      auth.authenticated = true
      await router.replace({ name: 'interviews' })
    } else if (response.status === 401) {
      error.value = t('auth.invalidCredentials')
    } else if (await isEmailNotAllowed(response)) {
      error.value = t('auth.notAllowed')
    } else if (response.status === 403 && !registering.value) {
      error.value = t('auth.confirmFirst')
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
  <main class="auth-page q-pa-md">
    <q-card class="auth-card">
      <q-card-section>
        <h1 class="text-h5 q-my-none">{{ title }}</h1>
      </q-card-section>
      <q-card-section>
        <q-spinner v-if="confirming" :aria-label="t('auth.verifying')" />
        <q-form v-else class="q-gutter-md" @submit="submit">
          <div v-if="notice" role="status">{{ notice }}</div>
          <div v-if="error" class="text-negative" role="alert">{{ error }}</div>
          <q-input v-model="email" outlined type="email" :label="t('auth.email')" autocomplete="username" required />
          <PasswordInput
            :key="String(registering)"
            v-model="password"
            :label="t('auth.password')"
            :hint="registering ? t('auth.passwordHint') : undefined"
            :autocomplete="registering ? 'new-password' : 'current-password'"
            :minlength="registering ? 12 : 1"
          />
          <q-btn unelevated class="app-action app-mobile-wide" type="submit" :loading="busy" :label="registering ? t('auth.sendLink') : t('auth.signIn')" />
          <q-btn flat no-caps :disable="busy" :label="registering ? t('auth.existingAccount') : t('auth.createAccount')" @click="toggleMode" />
          <div v-if="!registering">
            <q-btn flat no-caps :label="t('auth.forgotPassword')" :to="{ name: 'forgot-password' }" />
          </div>
        </q-form>
      </q-card-section>
    </q-card>
  </main>
</template>

<style scoped>
.auth-page {
  display: grid;
  min-height: 100dvh;
  place-items: center;
}
.auth-card {
  width: min(100%, 28rem);
}
</style>
