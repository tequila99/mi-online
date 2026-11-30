export type PlatformKind = 'browser' | 'telegram'

export interface Platform {
  readonly kind: PlatformKind
  readonly canLogout: boolean
  initData(): string | null
  ready(): void
}

export class BrowserPlatform implements Platform {
  readonly kind = 'browser' as const
  readonly canLogout = true
  initData(): null { return null }
  ready(): void {}
}

export function hasTelegramLaunch(): boolean {
  try {
    return /tgWebAppData=/.test(window.location.hash)
      || performance.getEntriesByType('navigation').some((entry) => /tgWebAppData=/.test(entry.name))
      || sessionStorage.getItem('tapps/launchParams') !== null
  } catch { return /tgWebAppData=/.test(window.location.hash) }
}

export let platform: Platform = new BrowserPlatform()
export let telegramLaunchFailed = false

export async function createPlatform(): Promise<Platform> {
  if (!hasTelegramLaunch()) return new BrowserPlatform()
  try {
    const { createTelegramPlatform } = await import('./telegram')
    return await createTelegramPlatform()
  } catch {
    telegramLaunchFailed = true
    return new BrowserPlatform()
  }
}

export function detectPlatform(): Platform { return platform }
export function setPlatform(value: Platform): void { platform = value }

let initialization: Promise<Platform> | undefined
export function initializePlatform(): Promise<Platform> {
  initialization ??= createPlatform().then((value) => { setPlatform(value); return value })
  return initialization
}
