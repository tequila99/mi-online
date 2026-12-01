import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('@/platform', () => ({ platform: { kind: 'telegram', initData: () => 'signed-launch' } }))

beforeEach(() => {
  vi.resetModules()
    const NativeRequest = globalThis.Request
    vi.stubGlobal('Request', class extends NativeRequest {
      constructor(input: RequestInfo | URL, init?: RequestInit) {
        super(typeof input === 'string' ? new URL(input, 'http://localhost').href : input, init)
      }
    })
})
afterEach(() => vi.unstubAllGlobals())

describe('Telegram session', () => {
  it('shares initial exchange, keeps token in memory and renews a rejected token once', async () => {
    const fetch = vi.fn().mockResolvedValueOnce(Response.json({ access_token: 'first', expires_in: 900 }))
      .mockResolvedValueOnce(Response.json({ access_token: 'second', expires_in: 900 }))
    vi.stubGlobal('fetch', fetch)
    const { telegramToken } = await import('./telegram-session')
    expect(await Promise.all([telegramToken(), telegramToken()])).toEqual(['first', 'first'])
    expect(fetch).toHaveBeenCalledTimes(1)
    expect(await telegramToken('first')).toBe('second')
    expect(await telegramToken('first')).toBe('second')
    expect(fetch).toHaveBeenCalledTimes(2)
    expect(fetch.mock.calls[0]?.[1]).toMatchObject({ credentials: 'omit', body: JSON.stringify({ init_data: 'signed-launch' }) })
    expect(localStorage.getItem('mockint.token')).toBeNull()
  })
  it.each([new TypeError('Network unavailable'), new DOMException('Cancelled', 'AbortError')])('keeps the session on request failure: %s', async (failure) => {
    const fetch = vi.fn().mockResolvedValueOnce(Response.json({ access_token: 'valid', expires_in: 900 }))
      .mockRejectedValueOnce(failure)
    vi.stubGlobal('fetch', fetch)
    const { api, setupApiClient } = await import('./client')
    const unauthorized = vi.fn()
    setupApiClient(unauthorized)
    await expect(api.GET('/api/me')).rejects.toBe(failure)
    expect(unauthorized).not.toHaveBeenCalled()
  })
  it('reports access denial without cookie refresh', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('', { status: 403 })))
    const session = await import('./telegram-session')
    await expect(session.telegramToken()).rejects.toThrow()
    expect(session.telegramFailure).toBe('denied')
  })
  it('reports a network failure on sign in as unavailable, not as a stale launch', async () => {
    const failure = new TypeError('Network unavailable')
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(failure))
    const session = await import('./telegram-session')
    await expect(session.telegramToken()).rejects.toBe(failure)
    expect(session.telegramFailure).toBe('unavailable')
  })
  it('retries the API request once with a new Telegram token', async () => {
    const fetch = vi.fn(async (input: Request | string) => {
      if (typeof input === 'string') return Response.json({ access_token: fetch.mock.calls.length === 1 ? 'old' : 'new', expires_in: 900 })
      return input.headers.get('X-Mockint-Token') === 'old' ? new Response('', { status: 401 }) : Response.json({})
    })
    vi.stubGlobal('fetch', fetch)
    const { api } = await import('./client')
    await api.GET('/api/me')
    expect(fetch).toHaveBeenCalledTimes(4)
    expect(fetch.mock.calls.filter(([input]) => typeof input === 'string').map(([input]) => input)).toEqual(['/api/auth/telegram', '/api/auth/telegram'])
  })
})
