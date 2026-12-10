import { shallowRef, type Ref } from 'vue'

export type PlatformKind = 'browser' | 'telegram'

export interface PrimaryAction {
  label: string
  enabled: boolean
  loading?: boolean
  onClick(): void
}

export interface Platform {
  readonly kind: PlatformKind
  readonly canLogout: boolean
  readonly isIOS?: boolean
  openExternal(url: string): void
  initData(): string | null
  requestWriteAccess(): Promise<boolean>
  ready(): void
  backButton: { available: boolean; show(onClick: () => void): () => void }
  primaryAction: { available: boolean; set(action: PrimaryAction | null): void }
  haptics: { impact(style: 'light' | 'medium'): void; notify(kind: 'success' | 'error' | 'warning'): void }
  colorScheme: Readonly<Ref<'light' | 'dark' | null>>
  setChromeColors(header: string, background: string): void
  guardClosing(on: boolean): void
  /** The mini app became active again (Telegram `visibility_changed`); no-op outside Telegram. */
  onActivated(callback: () => void): () => void
}

export class BrowserPlatform implements Platform {
  readonly kind = 'browser' as const
  readonly canLogout = true
  openExternal(url: string): void { window.open(url, '_blank', 'noopener,noreferrer') }
  initData(): null { return null }
  async requestWriteAccess(): Promise<boolean> { return false }
  ready(): void {}
  readonly backButton = { available: false, show: () => () => {} }
  readonly primaryAction = { available: false, set() {} }
  readonly haptics = { impact() {}, notify() {} }
  readonly colorScheme = shallowRef(null)
  setChromeColors(): void {}
  guardClosing(): void {}
  onActivated(): () => void { return () => {} }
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
