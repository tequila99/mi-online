import { defineStore } from 'pinia'
import { ref } from 'vue'

import { i18n } from '@/i18n'
import { authRequest, refreshSession, revokeSession } from '@/api/auth'

export const useAuthStore = defineStore('auth', () => {
  const authenticated = ref(false)

  async function restore(): Promise<boolean> {
    if (!authenticated.value) {
      try {
        const response = await authRequest('session')
        authenticated.value = response.ok || (response.status === 401 && (await refreshSession()).ok)
      } catch {
        authenticated.value = false
      }
    }
    return authenticated.value
  }

  async function logout(): Promise<void> {
    const response = await revokeSession()
    if (!response.ok) throw new Error(i18n.global.t('auth.logoutFailed'))
    authenticated.value = false
  }

  return { authenticated, restore, logout }
})
