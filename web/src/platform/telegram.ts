import type { Platform } from '.'

export async function createTelegramPlatform(): Promise<Platform> {
  const sdk = await import('@tma.js/sdk-vue')
  sdk.init()
  const raw = sdk.retrieveRawInitData()
  if (!raw) throw new Error('Missing Telegram launch data')
  if (import.meta.env.VITE_TELEGRAM_DEBUG === true || new URLSearchParams(location.search).get('debug') === '1') {
    const { default: eruda } = await import('eruda')
    eruda.init()
  }
  return {
    kind: 'telegram',
    canLogout: false,
    initData: () => raw,
    ready() {
      // Older Telegram clients may lack a method; a missing one must not block the other.
      if (sdk.miniApp.ready.isAvailable()) sdk.miniApp.ready()
      if (sdk.viewport.expand.isAvailable()) sdk.viewport.expand()
    },
  }
}
