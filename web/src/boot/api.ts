import { defineBoot } from '#q-app'

import { setupApiClient } from '@/api/client'
import { platform, telegramLaunchFailed } from '@/platform'
import { useAuthStore } from '@/stores/auth'
import { useProfileStore } from '@/stores/profile'

export default defineBoot(({ router }) => {
  const auth = useAuthStore()
  const profile = useProfileStore()
  setupApiClient(() => {
    profile.clear()
    auth.authenticated = false
    auth.diagnostics = false
    void router.replace({ name: platform.kind === 'telegram' || telegramLaunchFailed ? 'telegram-denied' : 'login' })
  })
  router.beforeEach(async (to) => {
    if (telegramLaunchFailed && to.name !== 'telegram-denied') return { name: 'telegram-denied' }
    if (platform.kind === 'telegram' && to.name === 'login') return { name: 'interviews' }
    if (to.meta.public) return true
    if (await auth.restore()) {
      if (platform.kind === 'telegram' && !profile.profile) await profile.refresh()
      else void profile.refresh()
      return true
    }
    return { name: platform.kind === 'telegram' ? 'telegram-denied' : 'login' }
  })
})
