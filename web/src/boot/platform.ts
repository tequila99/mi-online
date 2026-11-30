import { defineBoot } from '#q-app'

import { PLATFORM_KEY } from '@/composables/platform'
import { initializePlatform } from '@/platform'

export default defineBoot(async ({ app, router }) => {
  const platform = await initializePlatform()
  app.provide(PLATFORM_KEY, platform)
  void router.isReady().then(() => platform.ready())
})
