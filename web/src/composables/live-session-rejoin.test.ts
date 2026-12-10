import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, disposePinia, type Pinia } from 'pinia'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { defineComponent } from 'vue'
import { ParticipantKind, RoomEvent } from 'livekit-client'

import { api } from '@/api/client'
import { PLATFORM_KEY } from '@/composables/platform'
import { BrowserPlatform } from '@/platform'
import { useLiveSession } from './live-session'

const sdk = vi.hoisted(() => ({
  attributes: vi.fn<(attrs: Record<string, string>) => Promise<void>>(),
  mic: vi.fn<(enabled: boolean) => Promise<void>>(),
  audio: vi.fn<() => Promise<void>>(),
  rpc: vi.fn<() => Promise<string>>(),
  register: vi.fn(),
  remove: vi.fn(),
  rooms: [] as { canPlaybackAudio: boolean; emit: (event: string, ...args: unknown[]) => void }[],
  agentAttributes: {} as Record<string, string>,
}))

vi.mock('livekit-client', async (original) => {
  const actual = await original<typeof import('livekit-client')>()
  return {
  ...actual,
  isBrowserSupported: () => true,
  Room: class {
    canPlaybackAudio = true
    state = 'connected'
    remoteParticipants = new Map([['agent', { kind: actual.ParticipantKind.AGENT, identity: 'agent', attributes: sdk.agentAttributes }]])
    localParticipant = { setAttributes: sdk.attributes, setMicrophoneEnabled: sdk.mic, performRpc: sdk.rpc }
    private handlers = new Map<string, (...args: unknown[]) => void>()
    constructor() { sdk.rooms.push(this) }
    on(event: string, handler: (...args: unknown[]) => void) { this.handlers.set(event, handler); return this }
    emit(event: string, ...args: unknown[]) { this.handlers.get(event)?.(...args) }
    connect = async () => {}
    startAudio = sdk.audio
    registerTextStreamHandler = () => {}
    disconnect = async () => { this.state = 'disconnected'; this.emit('disconnected') }
  },
  }
})
vi.mock('@/features/session/mediaPreflight', () => ({ preflight: async () => 'ok' }))
vi.mock('quasar', () => ({
  useInterval: () => {
    let timer: ReturnType<typeof setInterval> | undefined
    return {
      registerInterval: (callback: () => void, ms: number) => {
        sdk.register()
        clearInterval(timer)
        timer = setInterval(callback, ms)
      },
      removeInterval: () => { sdk.remove(); clearInterval(timer) },
    }
  },
}))

function visibility(state: 'visible' | 'hidden') {
  Object.defineProperty(document, 'visibilityState', { value: state, configurable: true })
}

let pinia: Pinia
let unmount: (() => void) | undefined

beforeEach(() => {
  vi.useFakeTimers()
  sdk.attributes.mockReset().mockResolvedValue(undefined)
  sdk.mic.mockReset().mockResolvedValue(undefined)
  sdk.audio.mockReset().mockResolvedValue(undefined)
  sdk.rpc.mockReset().mockResolvedValue("ok")
  sdk.register.mockClear()
  sdk.remove.mockClear()
  sdk.rooms.length = 0
  sdk.agentAttributes = {}
  visibility('visible')
  vi.stubGlobal('requestAnimationFrame', vi.fn(() => 1))
  vi.stubGlobal('cancelAnimationFrame', vi.fn())
  vi.stubGlobal('AudioContext', class {
    state = 'running'
    addEventListener = vi.fn()
    removeEventListener = vi.fn()
    resume = async () => { this.state = 'running' }
    close = async () => { this.state = 'closed' }
  })
  vi.spyOn(api, 'POST').mockResolvedValue({
    data: { url: 'wss://room', room: 'room', token: 'token' }, response: new Response(),
  })
  vi.spyOn(api, 'GET').mockResolvedValue({ response: new Response(null, { status: 503 }) })
  pinia = createPinia()
})

afterEach(() => {
  visibility('visible')
  unmount?.()
  unmount = undefined
  disposePinia(pinia)
  vi.useRealTimers()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

function session(telegram = false) {
  let live!: ReturnType<typeof useLiveSession>
  const platform = new BrowserPlatform()
  if (telegram) Object.defineProperty(platform, 'kind', { value: 'telegram' })
  const wrapper = mount(defineComponent({
    setup() { live = useLiveSession(() => 'session'); return () => null },
  }), { global: { plugins: [pinia], provide: { [PLATFORM_KEY as symbol]: platform } } })
  unmount = () => wrapper.unmount()
  return live
}


const agent = { kind: ParticipantKind.AGENT, identity: 'agent' }

async function liveThenDrop(telegram = false) {
  const live = session(telegram)
  await live.connect()
  expect(live.phase.value).toBe('live')
  visibility('hidden')
  sdk.rooms[0]!.emit(RoomEvent.Disconnected)
  expect(live.phase.value).toBe('dropped')
  return live
}

function show() {
  visibility('visible')
  document.dispatchEvent(new Event('visibilitychange'))
}

it('rejoins by itself when the page becomes visible after a drop', async () => {
  const live = await liveThenDrop()
  await vi.advanceTimersByTimeAsync(20000)
  expect(sdk.rooms).toHaveLength(1) // hidden: no attempts
  show()
  await vi.advanceTimersByTimeAsync(0)
  await flushPromises()
  expect(sdk.rooms).toHaveLength(2)
  expect(live.phase.value).toBe('live')
})

it('a network error keeps the drop and retries with backoff without a fallback', async () => {
  const live = await liveThenDrop(true)
  const post = vi.spyOn(api, 'POST')
  post.mockClear()
  post.mockRejectedValue(new TypeError('offline'))
  show()
  await vi.advanceTimersByTimeAsync(0)
  expect(post).toHaveBeenCalledTimes(1)
  expect(live.phase.value).toBe('dropped')
  expect(live.fallback.value).toBeNull()
  expect(live.error.value).toBe('')
  await vi.advanceTimersByTimeAsync(1900)
  expect(post).toHaveBeenCalledTimes(1)
  await vi.advanceTimersByTimeAsync(200)
  expect(post).toHaveBeenCalledTimes(2)
  post.mockResolvedValue({ data: { url: 'wss://room', room: 'room', token: 'token' }, response: new Response() })
  await vi.advanceTimersByTimeAsync(4100)
  await flushPromises()
  expect(live.phase.value).toBe('live')
  expect(post).toHaveBeenCalledTimes(3)
})

it('a closed interview after a drop ends quietly and asks for the report', async () => {
  const live = await liveThenDrop()
  vi.spyOn(api, 'POST').mockResolvedValue({ error: {}, response: new Response(null, { status: 409 }) } as never)
  show()
  await vi.advanceTimersByTimeAsync(0)
  await flushPromises()
  expect(live.phase.value).toBe('ended')
  expect(live.closedWhileAway.value).toBe(true)
  expect(live.error.value).toBe('')
})

it('disposing removes the listeners and the retry timer', async () => {
  await liveThenDrop()
  const post = vi.spyOn(api, 'POST')
  post.mockClear()
  unmount?.()
  unmount = undefined
  show()
  window.dispatchEvent(new Event('online'))
  await vi.advanceTimersByTimeAsync(30000)
  expect(post).not.toHaveBeenCalled()
})

it('follows the interview clock published by the agent', async () => {
  const live = session()
  await live.connect()
  const room = sdk.rooms[0]!
  room.emit(RoomEvent.ParticipantAttributesChanged, { 'mockint.clock': '' }, {
    ...agent, attributes: { 'mockint.clock': JSON.stringify({ elapsed_s: 120, frozen: false }) },
  })
  expect(live.elapsedS.value).toBe(120)
  await vi.advanceTimersByTimeAsync(3000)
  expect(live.elapsedS.value).toBe(123)
  room.emit(RoomEvent.ParticipantAttributesChanged, { 'mockint.clock': '' }, {
    ...agent, attributes: { 'mockint.clock': JSON.stringify({ elapsed_s: 130, frozen: true }) },
  })
  await vi.advanceTimersByTimeAsync(5000)
  expect(live.elapsedS.value).toBe(130)
})

it('unlocking audio in a dead room connects again', async () => {
  const live = await liveThenDrop()
  ;(sdk.rooms[0] as unknown as { state: string }).state = 'disconnected'
  const post = vi.spyOn(api, 'POST')
  post.mockClear()
  visibility('visible')
  await live.unlockAudio()
  expect(post).toHaveBeenCalledTimes(1)
})

it('blocked playback outside Telegram asks for a tap instead of failing', async () => {
  sdk.audio.mockRejectedValue(new Error('NotAllowedError'))
  const live = session()
  await live.connect()
  expect(live.phase.value).toBe('live')
  expect(live.needsAudioUnlock.value).toBe(true)
  expect(live.error.value).toBe('')
})

it('unlocking audio while LiveKit restores the room does not reconnect', async () => {
  const live = session()
  await live.connect()
  sdk.rooms[0]!.emit(RoomEvent.Reconnecting)
  ;(sdk.rooms[0] as unknown as { state: string }).state = 'reconnecting'
  const post = vi.spyOn(api, 'POST')
  post.mockClear()
  await live.unlockAudio()
  expect(post).not.toHaveBeenCalled()
  expect(live.phase.value).toBe('reconnecting')
})
