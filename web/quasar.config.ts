// Quasar CLI + Vite, SPA mode (ADR-002). Layout follows the reference repo tequila99/githuman.
// https://v2.quasar.dev/quasar-cli-vite/quasar-config-file

import { defineConfig } from '#q-app'

export default defineConfig(() => ({
  // Capture Telegram launch before auth boot; stores are installed before API guards.
  boot: ['platform', 'pinia', 'icons', 'i18n', 'api'],

  css: ['app.scss'],

  build: {
    target: { browser: ['chrome103', 'edge111', 'firefox114', 'safari16.4', 'ios16.4'] },
    typescript: { strict: true, vueShim: true },
    // Hash routing: a Telegram Mini App and any static host work without a fallback rule.
    vueRouterMode: 'hash',
    filenameBasedRouting: false,
    distDir: 'dist',
    extendViteConf(viteConf) {
      // Define a boolean so production tree-shaking removes the diagnostic route.
      viteConf.define ??= {}
      viteConf.define['import.meta.env.VITE_TELEGRAM_DEBUG'] = JSON.stringify(process.env.VITE_TELEGRAM_DEBUG === 'true')
      viteConf.build ??= {}
      // Bundle fonts with the stylesheet so rendering needs no separate font request.
      viteConf.build.assetsInlineLimit = (filePath) => {
        // The wake-lock video must stay a real file: iOS refuses to play a data: URI in the background.
        if (/[/\\]wake\.(?:webm|mp4)$/.test(filePath)) return false
        return /[/\\]@fontsource-variable[/\\](?:onest|golos-text)[/\\]files[/\\].+\.woff2$/.test(filePath)
          ? true
          : undefined
      }
    },
  },

  devServer: {
    open: false,
    proxy: {
      // Object form, as in the reference: changeOrigin stays false so Host is not rewritten.
      '/mcp': { target: process.env.MOCKINT_DEV_API ?? 'http://localhost:8000', changeOrigin: false },
      '/api': {
        target: process.env.MOCKINT_DEV_API ?? 'http://localhost:8000',
        changeOrigin: false,
        ws: true,
        xfwd: true,
      },
    },
  },

  framework: {
    config: { dark: 'auto' },
    plugins: ['LocalStorage', 'Notify', 'Dialog'],
  },

  animations: [],
}))
