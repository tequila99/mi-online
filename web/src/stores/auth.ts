import { defineStore } from 'pinia'
import { ref } from 'vue'

import { platform } from '@/platform'
import { telegramToken } from '@/api/telegram-session'
import { i18n } from '@/i18n'
import { useProfileStore } from '@/stores/profile'
import { authRequest, refreshSession, revokeSession } from '@/api/auth'

async function readDiagnostics(response: Response): Promise<boolean> {
  const body: unknown = await response.clone().json().catch(() => null)
  return typeof body === 'object' && body !== null && (body as { diagnostics?: unknown }).diagnostics === true
}

export const useAuthStore = defineStore('auth', () => {
  const authenticated = ref(false)
  const diagnostics = ref(false)

  async function restore(): Promise<boolean> {
    if (platform.kind === 'telegram') {
      try {
        await telegramToken()
        authenticated.value = true
        diagnostics.value = false
      } catch { authenticated.value = false }
      return authenticated.value
    }
    if (!authenticated.value) {
      try {
        const response = await authRequest('session')
        let session = response
        if (response.status === 401 && (await refreshSession()).ok) session = await authRequest('session')
        authenticated.value = session.ok
        diagnostics.value = session.ok && (await readDiagnostics(session))
      } catch {
        authenticated.value = false
      }
    }
    return authenticated.value
  }

  /** Pick up the privileges of a session that was just opened by signing in. */
  async function signedIn(): Promise<void> {
    authenticated.value = true
    diagnostics.value = await authRequest('session').then(readDiagnostics, () => false)
  }

  async function logout(): Promise<void> {
    if (!platform.canLogout) return
    const response = await revokeSession()
    if (!response.ok) throw new Error(i18n.global.t('auth.logoutFailed'))
    useProfileStore().clear()
    authenticated.value = false
    diagnostics.value = false
  }

  return { authenticated, diagnostics, restore, signedIn, logout }
})
