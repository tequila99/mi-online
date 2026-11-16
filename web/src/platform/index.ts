/**
 * Runtime environment adapter (ADR-001 R10).
 * The app core talks to this interface only; Telegram Mini App support plugs in here (stage 3).
 */
export type PlatformKind = 'browser' | 'telegram'

export interface Platform {
  readonly kind: PlatformKind
  /** Signal that the UI is ready (Mini App: expand + ready). */
  ready(): void
}

export class BrowserPlatform implements Platform {
  readonly kind = 'browser' as const
  ready(): void {}
}

/**
 * Detects the environment. Stage 3 adds a TelegramPlatform chosen when
 * `window.Telegram.WebApp.initData` is present; until then every host gets the browser adapter.
 */
export function detectPlatform(): Platform {
  return new BrowserPlatform()
}
