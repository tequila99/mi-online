import { mount } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { defineComponent, ref } from 'vue'

import { PLATFORM_KEY } from '@/composables/platform'
import { BrowserPlatform } from '@/platform'
import { useScreenWakeLock } from './wakeLock'

class Sentinel {
  released = false
  private listeners: (() => void)[] = []
  addEventListener(_: string, fn: () => void) { this.listeners.push(fn) }
  release = vi.fn(async () => { this.released = true; this.listeners.forEach((fn) => fn()) })
}

let request: ReturnType<typeof vi.fn>
let play: ReturnType<typeof vi.fn>
let unmount: (() => void) | undefined

function visibility(state: 'visible' | 'hidden') {
  Object.defineProperty(document, 'visibilityState', { value: state, configurable: true })
}

beforeEach(() => {
  visibility('visible')
  request = vi.fn(async () => new Sentinel())
  Object.defineProperty(navigator, 'wakeLock', { value: { request }, configurable: true })
  play = vi.fn(async () => undefined)
  vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => undefined)
  vi.spyOn(HTMLMediaElement.prototype, 'play').mockImplementation(play as never)
})

afterEach(() => {
  unmount?.()
  unmount = undefined
  Reflect.deleteProperty(navigator, 'wakeLock')
  document.querySelectorAll('video').forEach((v) => v.remove())
  vi.restoreAllMocks()
})

function setup(active = ref(false), options: { telegramIOS?: boolean } = {}) {
  const platform = new BrowserPlatform()
  if (options.telegramIOS) {
    Object.defineProperty(platform, 'kind', { value: 'telegram' })
    Object.defineProperty(platform, 'isIOS', { value: true })
  }
  let api!: ReturnType<typeof useScreenWakeLock>
  const wrapper = mount(defineComponent({
    setup() { api = useScreenWakeLock(() => active.value); return () => null },
  }), { global: { provide: { [PLATFORM_KEY as symbol]: platform } } })
  unmount = () => wrapper.unmount()
  return { api, active }
}

const flush = () => new Promise((resolve) => setTimeout(resolve, 0))

it('requests the lock when active and again when the page returns', async () => {
  const { active } = setup()
  expect(request).not.toHaveBeenCalled()
  active.value = true
  await flush()
  expect(request).toHaveBeenCalledWith('screen')
  const first = await request.mock.results[0]!.value as Sentinel
  await first.release() // the browser drops the lock when the page is hidden
  document.dispatchEvent(new Event('visibilitychange'))
  await flush()
  expect(request).toHaveBeenCalledTimes(2)
})

it('releases on deactivation and on dispose', async () => {
  const { active } = setup(ref(true))
  await flush()
  const lock = await request.mock.results[0]!.value as Sentinel
  active.value = false
  await flush()
  expect(lock.release).toHaveBeenCalled()
  active.value = true
  await flush()
  const second = await request.mock.results[1]!.value as Sentinel
  unmount?.()
  unmount = undefined
  expect(second.release).toHaveBeenCalled()
})

it('falls back to a video when the API is missing or rejects', async () => {
  request.mockRejectedValue(new Error('NotAllowedError'))
  setup(ref(true))
  await flush()
  expect(document.querySelector('video')).not.toBeNull()
  expect(play).toHaveBeenCalled()
  Reflect.deleteProperty(navigator, 'wakeLock')
  document.querySelectorAll('video').forEach((v) => v.remove())
  play.mockClear()
  setup(ref(true))
  await flush()
  expect(play).toHaveBeenCalled()
})

it('uses the video straight away in Telegram on iOS and primes it synchronously', async () => {
  const { api } = setup(ref(false), { telegramIOS: true })
  api.prime()
  expect(play).toHaveBeenCalledTimes(1) // no await in between
  expect(request).not.toHaveBeenCalled()
  const video = document.querySelector('video')!
  expect(video.style.display).not.toBe('none')
})

it('never throws when everything is refused', async () => {
  request.mockRejectedValue(new Error('x'))
  play.mockRejectedValue(new Error('y'))
  const { api } = setup(ref(true))
  expect(() => api.prime()).not.toThrow()
  await flush()
})
