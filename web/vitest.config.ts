import { fileURLToPath, URL } from 'node:url'

import vue from '@vitejs/plugin-vue'
import { defineConfig } from 'vitest/config'

// Quasar owns the app build; vitest only needs the Vue plugin and the `@` alias.
export default defineConfig({
  plugins: [vue()],
  resolve: { alias: [
    { find: '@', replacement: fileURLToPath(new URL('./src', import.meta.url)) },
    { find: /^quasar$/, replacement: 'quasar/dist/quasar.client.js' },
  ] },
  test: { environment: 'jsdom', include: ['src/**/*.test.ts'] },
})
