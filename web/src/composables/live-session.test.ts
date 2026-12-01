import { mount } from '@vue/test-utils'
import { createPinia, disposePinia, setActivePinia, type Pinia } from 'pinia'
import { afterEach, expect, it, vi } from 'vitest'
import { defineComponent } from 'vue'
import { PLATFORM_KEY } from '@/composables/platform'
import type { Platform } from '@/platform'

import { api } from '@/api/client'
import { i18n } from '@/i18n'
import { useLiveSession } from './live-session'

const livekit = vi.hoisted(() => ({ supported: true }))
vi.mock('livekit-client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('livekit-client')>()),
  isBrowserSupported: () => livekit.supported,
}))
vi.mock('quasar', () => ({ useInterval: () => ({ registerInterval: vi.fn(), removeInterval: vi.fn() }) }))
afterEach(() => { livekit.supported = true; vi.restoreAllMocks(); vi.unstubAllGlobals() })

function mountSession(pinia: Pinia, platform?: Platform) {
  let live!: ReturnType<typeof useLiveSession>
  const wrapper = mount(defineComponent({
    setup() {
      live = useLiveSession(() => 'session')
      return () => null
    },
  }), { global: { plugins: [pinia], provide: platform ? { [PLATFORM_KEY as symbol]: platform } : {} } })
  return { live, wrapper }
}


it.each([409, 429])('keeps a quota-denied interview unstarted for HTTP %s', async (status) => {
  const pinia = createPinia()
  setActivePinia(pinia)
  vi.stubGlobal('cancelAnimationFrame', vi.fn())
  vi.spyOn(api, 'POST').mockResolvedValue({ error: { detail: 'quota', allowed_max_min: 0, remaining_today_min: 0, resets_at: '2026-12-01T00:00:00Z' }, response: new Response(null, { status }) })
  vi.spyOn(api, 'GET').mockResolvedValue({ response: new Response(null, { status: 503 }) })
  const { live, wrapper } = mountSession(pinia)
  await live.connect()
  expect(live.phase.value).toBe('idle')
  expect(live.error.value).not.toBe(i18n.global.t('session.closed'))
  expect(live.error.value).toContain(i18n.global.t('quota.exhausted', { time: new Intl.DateTimeFormat(i18n.global.locale.value, { hour: '2-digit', minute: '2-digit' }).format(new Date('2026-12-01T00:00:00Z')) }))
  wrapper.unmount()
  disposePinia(pinia)
})

it('still treats an ordinary 409 as a closed interview', async () => {
  const pinia = createPinia()
  setActivePinia(pinia)
  vi.stubGlobal('cancelAnimationFrame', vi.fn())
  vi.spyOn(api, 'POST').mockResolvedValue({ error: { detail: 'session is completed' }, response: new Response(null, { status: 409 }) })
  const { live, wrapper } = mountSession(pinia)
  await live.connect()
  expect(live.phase.value).toBe('ended')
  expect(live.error.value).toBe(i18n.global.t('session.closed'))
  wrapper.unmount()
  disposePinia(pinia)
})

it.each(['mic-denied', 'mic-unavailable', 'timeout', 'playback-blocked'] as const)(
  'never requests a token on Telegram preflight %s', async (result) => {
    const { BrowserPlatform } = await import('@/platform')
    const media = await import('@/features/session/mediaPreflight')
    vi.spyOn(media, 'preflight').mockResolvedValue(result)
    vi.stubGlobal('AudioContext', class { resume = vi.fn().mockResolvedValue(undefined); close = vi.fn().mockResolvedValue(undefined) })
    vi.stubGlobal('cancelAnimationFrame', vi.fn())
    const post = vi.spyOn(api, 'POST')
    const pinia = createPinia()
    const platform: Platform = new BrowserPlatform()
    Object.defineProperty(platform, 'kind', { value: 'telegram' })
    const { live, wrapper } = mountSession(pinia, platform)
    await live.connect()
    expect(post).not.toHaveBeenCalled()
    expect(live.phase.value).toBe('idle')
    expect(live.needsAudioUnlock.value).toBe(result === 'playback-blocked')
    expect(live.fallback.value).toBe(result === 'playback-blocked' ? null : result)
    wrapper.unmount()
    disposePinia(pinia)
  },
)

it('offers browser fallback if audio resume never settles after a new gesture', async () => {
  vi.useFakeTimers()
  const { BrowserPlatform } = await import('@/platform')
  const media = await import('@/features/session/mediaPreflight')
  vi.spyOn(media, 'preflight').mockResolvedValue('playback-blocked')
  vi.stubGlobal('AudioContext', class {
    resume = vi.fn().mockImplementation(() => new Promise(() => {}))
    close = vi.fn().mockResolvedValue(undefined)
  })
  vi.stubGlobal('cancelAnimationFrame', vi.fn())
  const platform: Platform = new BrowserPlatform()
  Object.defineProperty(platform, 'kind', { value: 'telegram' })
  const pinia = createPinia()
  const { live, wrapper } = mountSession(pinia, platform)
  await live.connect()
  expect(live.needsAudioUnlock.value).toBe(true)
  const unlocking = live.unlockAudio()
  await vi.advanceTimersByTimeAsync(3000)
  await unlocking
  expect(live.needsAudioUnlock.value).toBe(false)
  expect(live.fallback.value).toBe('playback-blocked')
  wrapper.unmount()
  disposePinia(pinia)
  vi.useRealTimers()
})

it('hands off to the browser without a token when Telegram has no WebRTC', async () => {
  livekit.supported = false
  const { BrowserPlatform } = await import('@/platform')
  vi.stubGlobal('AudioContext', class { resume = vi.fn().mockResolvedValue(undefined); close = vi.fn().mockResolvedValue(undefined) })
  vi.stubGlobal('cancelAnimationFrame', vi.fn())
  const post = vi.spyOn(api, 'POST')
  const pinia = createPinia()
  const platform: Platform = new BrowserPlatform()
  Object.defineProperty(platform, 'kind', { value: 'telegram' })
  const { live, wrapper } = mountSession(pinia, platform)
  await live.connect()
  expect(post).not.toHaveBeenCalled()
  expect(live.phase.value).toBe('idle')
  expect(live.fallback.value).toBe('device-error')
  expect(live.error.value).toBe('')
  wrapper.unmount()
  disposePinia(pinia)
})
