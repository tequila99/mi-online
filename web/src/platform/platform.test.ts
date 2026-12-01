import { afterEach, describe, expect, it, vi } from 'vitest'

import { BrowserPlatform, createPlatform, hasTelegramLaunch } from '.'

vi.mock('./telegram', () => ({ createTelegramPlatform: vi.fn(async () => ({
  kind: 'telegram', canLogout: false, initData: () => 'signed-launch', ready: vi.fn(),
})) }))

afterEach(() => { sessionStorage.clear(); location.hash = ''; vi.restoreAllMocks() })

describe('platform', () => {
  it('keeps SDK unloaded in browser mode', async () => {
    const platform = await createPlatform()
    expect(platform).toBeInstanceOf(BrowserPlatform)
    expect(platform.canLogout).toBe(true)
    expect(platform.initData()).toBeNull()
    expect(() => platform.ready()).not.toThrow()
  })
  it('recognizes Telegram hash after the router inserts a slash', async () => {
    location.hash = '#/tgWebAppData=signed&tgWebAppVersion=8.0'
    expect(hasTelegramLaunch()).toBe(true)
    expect((await createPlatform()).kind).toBe('telegram')
  })
  it('recognizes persisted launch params and original navigation URL', () => {
    sessionStorage.setItem('tapps/launchParams', '{}')
    expect(hasTelegramLaunch()).toBe(true)
    sessionStorage.clear()
    vi.spyOn(performance, 'getEntriesByType').mockReturnValue([{ name: 'https://example.com/#tgWebAppData=signed' } as PerformanceEntry])
    expect(hasTelegramLaunch()).toBe(true)
  })
})
