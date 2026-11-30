import { defineBoot } from '#q-app'

import { PLATFORM_KEY } from '@/composables/platform'
import { setupApiClient } from '@/api/client'
import { detectPlatform } from '@/platform'
import { useAuthStore } from '@/stores/auth'
import { useProfileStore } from '@/stores/profile'

export default defineBoot(({ app, router }) => {
  const auth = useAuthStore()
  const profile = useProfileStore()
  setupApiClient(() => {
    profile.clear()
    auth.authenticated = false
    auth.diagnostics = false
    void router.replace({ name: 'login' })
  })
  router.beforeEach(async (to) => {
    if (to.meta.public) return true
    if (await auth.restore()) {
      void profile.refresh()
      return true
    }
    return { name: 'login' }
  })

  const platform = detectPlatform()
  app.provide(PLATFORM_KEY, platform)
  router.isReady().then(() => platform.ready())
})
