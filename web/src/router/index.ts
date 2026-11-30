import { defineRouter } from '#q-app'
import { createRouter, createWebHashHistory } from 'vue-router'

import { initializePlatform } from '@/platform'

import { routes } from './routes'

export default defineRouter(async () => {
  // Capture SDK launch data before hash history adds a slash to Telegram's hash.
  await initializePlatform()
  return createRouter({
    scrollBehavior: () => ({ left: 0, top: 0 }),
    routes,
    history: createWebHashHistory(),
  })
})
