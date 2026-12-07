import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, disposePinia, type Pinia } from 'pinia'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { defineComponent } from 'vue'
import { ParticipantKind, RemoteAudioTrack, RoomEvent, Track } from 'livekit-client'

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
}))

vi.mock('livekit-client', async (original) => {
  const actual = await original<typeof import('livekit-client')>()
  return {
  ...actual,
  isBrowserSupported: () => true,
  Room: class {
    canPlaybackAudio = true
    state = 'connected'
    remoteParticipants = new Map([['agent', { kind: actual.ParticipantKind.AGENT, identity: 'agent' }]])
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

function deferred() {
  let resolve!: () => void
  let reject!: (error: Error) => void
  const promise = new Promise<void>((yes, no) => { resolve = yes; reject = no })
  return { promise, resolve, reject }
}

it('advertises first and sends ready only after audio and microphone settle', async () => {
  const mic = deferred()
  sdk.mic.mockReturnValueOnce(mic.promise)
  const live = session()
  const connecting = live.connect()
  await flushPromises()
  expect(sdk.attributes.mock.calls).toEqual([[{ 'mockint.client': '2' }]])
  expect(sdk.attributes.mock.invocationCallOrder[0]).toBeLessThan(sdk.audio.mock.invocationCallOrder[0]!)
  expect(sdk.audio.mock.invocationCallOrder[0]).toBeLessThan(sdk.mic.mock.invocationCallOrder[0]!)
  await vi.advanceTimersByTimeAsync(5000)
  expect(live.elapsedS.value).toBe(0)
  mic.resolve()
  await connecting
  expect(sdk.attributes).toHaveBeenLastCalledWith({
    'mockint.ready': '1', 'mockint.ready_info': JSON.stringify({ audio: 'running', mic: 'enabled' }),
  })
  await vi.advanceTimersByTimeAsync(2000)
  expect(live.elapsedS.value).toBe(2)
})

it('a microphone refusal still marks a listening client ready', async () => {
  sdk.mic.mockRejectedValueOnce(new DOMException('denied', 'NotAllowedError'))
  const live = session()
  await live.connect()
  expect(live.phase.value).toBe('live')
  expect(live.micEnabled.value).toBe(false)
  expect(sdk.attributes).toHaveBeenLastCalledWith({
    'mockint.ready': '1', 'mockint.ready_info': JSON.stringify({ audio: 'running', mic: 'denied' }),
  })
  expect(sdk.register).toHaveBeenCalledOnce()
})

it('uses legacy mode when the token does not allow attributes', async () => {
  sdk.attributes.mockRejectedValue(new Error('permission denied'))
  const live = session()
  await live.connect()
  expect(live.phase.value).toBe('live')
  expect(sdk.attributes).toHaveBeenCalledTimes(1)
  expect(sdk.register).toHaveBeenCalledOnce()
})

it('sends ready after a new gesture unlocks playback', async () => {
  sdk.audio.mockImplementationOnce(async () => { sdk.rooms[0]!.canPlaybackAudio = false })
  const live = session(true)
  await live.connect()
  expect(live.needsAudioUnlock.value).toBe(true)
  expect(sdk.attributes).toHaveBeenCalledTimes(1)
  sdk.audio.mockImplementationOnce(async () => { sdk.rooms[0]!.canPlaybackAudio = true })
  await live.unlockAudio()
  expect(live.needsAudioUnlock.value).toBe(false)
  expect(sdk.attributes).toHaveBeenCalledTimes(2)
  expect(sdk.register).toHaveBeenCalledOnce()
  await live.unlockAudio()
  expect(sdk.attributes).toHaveBeenCalledTimes(2)
})

it('late audio success after timeout starts the clock and sends ready once', async () => {
  const audio = deferred()
  sdk.audio.mockImplementationOnce(() => {
    sdk.rooms[0]!.canPlaybackAudio = false
    return audio.promise
  })
  const live = session(true)
  const connecting = live.connect()
  await flushPromises()
  await vi.advanceTimersByTimeAsync(3000)
  await connecting
  expect(live.needsAudioUnlock.value).toBe(true)
  expect(sdk.attributes).toHaveBeenCalledTimes(1)
  audio.resolve()
  sdk.rooms[0]!.canPlaybackAudio = true
  sdk.rooms[0]!.emit(RoomEvent.AudioPlaybackStatusChanged)
  await flushPromises()
  expect(live.needsAudioUnlock.value).toBe(false)
  expect(sdk.attributes).toHaveBeenCalledTimes(2)
  expect(sdk.register).toHaveBeenCalledOnce()
})

it('restores the interval on reconnect and preserves the first start', async () => {
  const live = session()
  await live.connect()
  await vi.advanceTimersByTimeAsync(2000)
  expect(live.elapsedS.value).toBe(2)
  sdk.rooms[0]!.emit(RoomEvent.Disconnected)
  await live.connect()
  await vi.advanceTimersByTimeAsync(1000)
  expect(live.elapsedS.value).toBe(3)
  expect(sdk.register).toHaveBeenCalledTimes(2)
  expect(sdk.attributes).toHaveBeenCalledTimes(4)
})

it('does not send ready or restart timers after unmount during a microphone prompt', async () => {
  const mic = deferred()
  sdk.mic.mockReturnValueOnce(mic.promise)
  const live = session()
  const connecting = live.connect()
  await flushPromises()
  unmount?.()
  unmount = undefined
  mic.resolve()
  await connecting
  expect(sdk.attributes).toHaveBeenCalledTimes(1)
  expect(sdk.register).not.toHaveBeenCalled()
})

it('an old advertisement failure cannot disable readiness in the new room', async () => {
  const oldAdvertisement = deferred()
  const newMic = deferred()
  sdk.attributes.mockReturnValueOnce(oldAdvertisement.promise)
  const live = session()
  const firstConnect = live.connect()
  await flushPromises()
  sdk.rooms[0]!.emit(RoomEvent.Disconnected)
  sdk.mic.mockReturnValueOnce(newMic.promise)
  const secondConnect = live.connect()
  await flushPromises()
  expect(sdk.attributes).toHaveBeenCalledTimes(2)
  oldAdvertisement.reject(new Error('old room gone'))
  await firstConnect
  newMic.resolve()
  await secondConnect
  expect(sdk.attributes).toHaveBeenCalledTimes(3)
  expect(sdk.attributes.mock.calls[2]![0]['mockint.ready']).toBe('1')
  expect(sdk.register).toHaveBeenCalledOnce()
})

it('an old ready failure cannot disable readiness in the new room', async () => {
  const oldReady = deferred()
  const newMic = deferred()
  sdk.attributes.mockResolvedValueOnce(undefined).mockReturnValueOnce(oldReady.promise)
  const live = session()
  const firstConnect = live.connect()
  await flushPromises()
  sdk.rooms[0]!.emit(RoomEvent.Disconnected)
  sdk.mic.mockReturnValueOnce(newMic.promise)
  const secondConnect = live.connect()
  await flushPromises()
  oldReady.reject(new Error('old room gone'))
  await firstConnect
  newMic.resolve()
  await secondConnect
  expect(sdk.attributes.mock.calls[3]![0]['mockint.ready']).toBe('1')
  expect(sdk.register).toHaveBeenCalledOnce()
})

it('late audio completion from an ended room cannot restore live phase', async () => {
  const audio = deferred()
  sdk.audio.mockReturnValueOnce(audio.promise)
  const live = session()
  const connecting = live.connect()
  await flushPromises()
  await live.end()
  audio.resolve()
  await connecting
  expect(live.phase.value).toBe('ended')
  expect(sdk.attributes).toHaveBeenCalledTimes(1)
  expect(sdk.mic).not.toHaveBeenCalled()
  expect(sdk.register).not.toHaveBeenCalled()
})

it('ending during audio startup keeps ended phase while the end RPC is pending', async () => {
  const audio = deferred()
  const end = deferred()
  sdk.audio.mockReturnValueOnce(audio.promise)
  sdk.rpc.mockImplementationOnce(async () => { await end.promise; return 'ok' })
  const live = session()
  const connecting = live.connect()
  await flushPromises()
  const ending = live.end()
  expect(live.phase.value).toBe('ended')
  audio.resolve()
  await connecting
  expect(live.phase.value).toBe('ended')
  expect(sdk.mic).not.toHaveBeenCalled()
  expect(sdk.attributes).toHaveBeenCalledTimes(1)
  expect(sdk.register).not.toHaveBeenCalled()
  end.resolve()
  await ending
  expect(live.phase.value).toBe('ended')
})

it('sends stats only while live and stops on end', async () => {
  const live = session()
  await live.connect()
  await vi.advanceTimersByTimeAsync(0)
  expect(sdk.rpc).toHaveBeenCalledWith(expect.objectContaining({
    method: 'stats', destinationIdentity: 'agent',
    payload: JSON.stringify({ can_playback: true, audio_context: 'running' }),
  }))
  const count = sdk.rpc.mock.calls.length
  sdk.rooms[0]!.emit(RoomEvent.Reconnecting)
  await vi.advanceTimersByTimeAsync(20_000)
  expect(sdk.rpc).toHaveBeenCalledTimes(count)
  sdk.rooms[0]!.emit(RoomEvent.Reconnected)
  await vi.advanceTimersByTimeAsync(10_000)
  expect(sdk.rpc).toHaveBeenCalledTimes(count + 1)
  await live.end()
  const ended = sdk.rpc.mock.calls.length
  await vi.advanceTimersByTimeAsync(20_000)
  expect(sdk.rpc).toHaveBeenCalledTimes(ended)
})

it('captures losses during the greeting when the agent track arrives after connect', async () => {
  const live = session()
  await live.connect()
  await vi.advanceTimersByTimeAsync(1000)
  const getStats = vi.fn(async () => new Map([
    ['audio', { id: 'audio', type: 'inbound-rtp', kind: 'audio', packetsReceived: 0, packetsLost: 0 }],
  ]) as unknown as RTCStatsReport)
  const track = Object.create(RemoteAudioTrack.prototype) as RemoteAudioTrack
  Object.defineProperties(track, {
    kind: { value: Track.Kind.Audio },
    mediaStreamTrack: { value: {} },
    receiver: { value: { getStats } },
  })
  vi.spyOn(track, 'attach').mockReturnValue(document.createElement('audio'))
  vi.spyOn(track, 'detach').mockReturnValue(document.createElement('audio'))
  vi.spyOn(track, 'setVolume').mockImplementation(() => {})
  sdk.rooms[0]!.emit(RoomEvent.TrackSubscribed, track, {}, { kind: ParticipantKind.AGENT })
  await vi.advanceTimersByTimeAsync(0)
  expect(getStats).toHaveBeenCalledTimes(1) // baseline at subscription, before the greeting
  getStats.mockResolvedValue(new Map([
    ['audio', { id: 'audio', type: 'inbound-rtp', kind: 'audio', packetsReceived: 90, packetsLost: 10 }],
  ]) as unknown as RTCStatsReport)
  await vi.advanceTimersByTimeAsync(10_000)
  expect(sdk.rpc).toHaveBeenLastCalledWith(expect.objectContaining({
    method: 'stats', payload: JSON.stringify({ can_playback: true, audio_context: 'running',
      packets_received: 90, packets_lost: 10 }),
  }))
})
