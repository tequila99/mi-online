import { createPinia, disposePinia, setActivePinia, type Pinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { nextTick } from 'vue'

import { api, type Schemas } from '@/api/client'
import { i18n } from '@/i18n'
import { useProfileStore } from './profile'

function me(allowed: number): Schemas['MeResponse'] {
  return {
    user_id: 'user', unlimited: false, language: 'ru',
    mcp_enabled: false, mcp_url: "",
    tier: { code: 'free', name: 'Free', daily_minutes: 10, max_session_minutes: 10 },
    quota: { allowed_max_min: allowed, remaining_today_min: allowed, used_today_min: 10 - allowed,
      resets_at: '2026-12-01T00:00:00Z' },
  }
}

let pinia: Pinia
beforeEach(() => {
  vi.useFakeTimers()
  vi.setSystemTime(new Date('2026-11-30T23:59:59Z'))
  pinia = createPinia()
  setActivePinia(pinia)
})
afterEach(() => {
  disposePinia(pinia)
  vi.restoreAllMocks()
  vi.useRealTimers()
})

async function respond(data: Schemas['MeResponse']): Promise<void> {
  vi.spyOn(api, 'GET').mockResolvedValue({ data, response: new Response() })
  await useProfileStore().load()
}

describe('profile allowance', () => {
  it('applies the server language, allows only usable five-minute blocks and clears on logout', async () => {
    i18n.global.locale.value = 'en-US'
    await respond(me(0))
    const store = useProfileStore()
    expect(store.canCreate).toBe(false)
    expect(i18n.global.locale.value).toBe('ru-RU')
    await respond(me(5))
    expect(store.canCreate).toBe(true)
    expect(store.allowedMax).toBe(5)
    store.clear()
    expect(store.profile).toBeNull()
    expect(store.canCreate).toBe(false)
  })

  it('restores allowance at UTC midnight without navigation', async () => {
    await respond(me(0))
    await nextTick()
    const next = me(10)
    next.quota!.resets_at = '2026-12-02T00:00:00Z'
    vi.spyOn(api, 'GET').mockResolvedValue({ data: next, response: new Response() })
    await vi.advanceTimersByTimeAsync(1200)
    expect(useProfileStore().canCreate).toBe(true)
  })

  it('keeps the page usable after a profile failure and recovers on retry', async () => {
    vi.spyOn(api, 'GET').mockRejectedValue(new Error('offline'))
    const store = useProfileStore()
    await expect(store.refresh()).resolves.toBeUndefined()
    expect(store.failed).toBe(true)
    await respond(me(10))
    expect(store.failed).toBe(false)
  })

  it('persists a language change before changing the interface', async () => {
    await respond(me(10))
    const updated = { ...me(10), language: 'en' as const }
    const patch = vi.spyOn(api, 'PATCH').mockResolvedValue({ data: updated, response: new Response() })
    await useProfileStore().setLanguage('en-US')
    expect(patch).toHaveBeenCalledWith('/api/me', { body: { language: 'en' } })
    expect(i18n.global.locale.value).toBe('en-US')
  })
})

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((done) => { resolve = done })
  return { promise, resolve }
}

it('ignores a GET started before a language mutation', async () => {
  await respond(me(10))
  const get = deferred<{ data: Schemas['MeResponse']; response: Response }>()
  vi.spyOn(api, 'GET').mockReturnValueOnce(get.promise)
  const loading = useProfileStore().load()
  const updated = { ...me(10), language: 'en' as const }
  vi.spyOn(api, 'PATCH').mockResolvedValue({ data: updated, response: new Response() })
  await useProfileStore().setLanguage('en-US')
  get.resolve({ data: me(10), response: new Response() })
  await loading
  expect(useProfileStore().language).toBe('en')
  expect(i18n.global.locale.value).toBe('en-US')
})

it('ignores a mutation response after logout and prevents simultaneous mutations', async () => {
  await respond(me(10))
  const patch = deferred<{ data: Schemas['MeResponse']; response: Response }>()
  const request = vi.spyOn(api, 'PATCH').mockReturnValueOnce(patch.promise)
  const saving = useProfileStore().setLanguage('en-US')
  expect(useProfileStore().savingLanguage).toBe(true)
  await useProfileStore().setLanguage('ru-RU')
  expect(request).toHaveBeenCalledTimes(1)
  useProfileStore().clear()
  patch.resolve({ data: { ...me(10), language: 'en' }, response: new Response() })
  await saving
  expect(useProfileStore().profile).toBeNull()
  expect(useProfileStore().savingLanguage).toBe(false)
})
