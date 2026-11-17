import { defineBoot } from '#q-app'

import { PLATFORM_KEY } from '@/composables/platform'
import { setupApiClient } from '@/api/client'
import { detectPlatform } from '@/platform'
import { useAuthStore } from '@/stores/auth'

export default defineBoot(({ app, router }) => {
  const auth = useAuthStore()
  setupApiClient({
    getKey: () => auth.apiKey,
    onUnauthorized: () => {
      auth.markRejected()
    },
  })

  const platform = detectPlatform()
  app.provide(PLATFORM_KEY, platform)
  router.isReady().then(() => platform.ready())
})
