import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { startPlaybackStats, type PlaybackStats } from './playbackStats'

function report(inbound: Record<string, unknown> = {}, pair = false): RTCStatsReport {
  const entries = new Map<string, unknown>([
    ['audio', { id: 'audio', type: 'inbound-rtp', kind: 'audio', ...inbound }],
    ['video', { id: 'video', type: 'inbound-rtp', kind: 'video', packetsReceived: 9999 }],
  ])
  if (pair) {
    entries.set('transport', { type: 'transport', selectedCandidatePairId: 'selected' })
    entries.set('selected', { type: 'candidate-pair', currentRoundTripTime: .04 })
  }
  return entries as unknown as RTCStatsReport
}

const stops: (() => void)[] = []
beforeEach(() => vi.useFakeTimers())
afterEach(() => { stops.splice(0).forEach(stop => stop()); vi.useRealTimers() })

function harness() {
  const context = new EventTarget() as AudioContext
  Object.defineProperty(context, 'state', { value: 'running', configurable: true })
  const getStats = vi.fn<() => Promise<RTCStatsReport>>().mockResolvedValue(report())
  let track: { receiver: { getStats: typeof getStats } } | undefined = { receiver: { getStats } }
  let live = true
  let canPlayback = true
  const sent: PlaybackStats[] = []
  const send = vi.fn(async (stats: PlaybackStats) => { sent.push(stats) })
  const stop = startPlaybackStats({ track: () => track, isLive: () => live,
    context, canPlayback: () => canPlayback, send })
  stops.push(stop)
  return { context, getStats, send, sent, stop,
    setLive: (value: boolean) => { live = value },
    setCanPlayback: (value: boolean) => { canPlayback = value },
    setTrack: (value: typeof track) => { track = value },
    state: (value: string) => {
      Object.defineProperty(context, 'state', { value, configurable: true })
      context.dispatchEvent(new Event('statechange'))
    },
  }
}

it('sends window deltas and converts jitter, buffer delay and RTT to milliseconds', async () => {
  const h = harness()
  h.getStats.mockResolvedValue(report({ packetsReceived: 100, packetsLost: 2,
    jitterBufferDelay: 1, jitterBufferEmittedCount: 100, totalSamplesReceived: 1000,
    concealedSamples: 50, concealmentEvents: 1, insertedSamplesForDeceleration: 10,
    removedSamplesForAcceleration: 5 }))
  // Initial sample is already reading: it establishes a baseline without lifetime counters.
  await vi.advanceTimersByTimeAsync(10_000)
  expect(h.sent.at(-1)?.packets_received).toBeUndefined()
  h.getStats.mockResolvedValue(report({ packetsReceived: 190, packetsLost: 4, jitter: .02,
    jitterBufferDelay: 3, jitterBufferEmittedCount: 200, totalSamplesReceived: 2000,
    concealedSamples: 100, concealmentEvents: 3, insertedSamplesForDeceleration: 40,
    removedSamplesForAcceleration: 15, transportId: 'transport' }, true))
  await vi.advanceTimersByTimeAsync(10_000)
  expect(h.sent.at(-1)).toEqual({ packets_received: 90, packets_lost: 2,
    samples_received: 1000, concealed_samples: 50, concealment_events: 2,
    inserted_samples: 30, removed_samples: 10, jitter_ms: 20, jitter_buffer_ms: 20,
    rtt_ms: 40, audio_context: 'running', can_playback: true })
})

it('resets counters on track, receiver or inbound stream changes', async () => {
  const h = harness()
  h.getStats.mockResolvedValue(report({ packetsReceived: 100 }))
  await vi.advanceTimersByTimeAsync(10_000)
  const receiver = { getStats: h.getStats }
  const track = { receiver }
  h.setTrack(track)
  h.getStats.mockResolvedValue(report({ packetsReceived: 500 }))
  await vi.advanceTimersByTimeAsync(10_000)
  expect(h.sent.at(-1)?.packets_received).toBeUndefined()
  h.getStats.mockResolvedValue(report({ packetsReceived: 550 }))
  await vi.advanceTimersByTimeAsync(10_000)
  expect(h.sent.at(-1)?.packets_received).toBe(50)
  track.receiver = { getStats: h.getStats }
  await vi.advanceTimersByTimeAsync(10_000)
  expect(h.sent.at(-1)?.packets_received).toBeUndefined()
  h.getStats.mockResolvedValue(report({ id: 'replacement', packetsReceived: 900 }))
  await vi.advanceTimersByTimeAsync(10_000)
  expect(h.sent.at(-1)?.packets_received).toBeUndefined()
})

it('clamps late loss corrections and handles reset or missing browser counters', async () => {
  const h = harness()
  h.getStats.mockResolvedValue(report({ packetsLost: 4, packetsReceived: 100 }))
  await vi.advanceTimersByTimeAsync(10_000)
  h.getStats.mockResolvedValue(report({ packetsLost: -1, packetsReceived: 1,
    jitter: NaN, jitterBufferDelay: 0, jitterBufferEmittedCount: 0 }))
  await vi.advanceTimersByTimeAsync(10_000)
  expect(h.sent.at(-1)).toEqual({ packets_lost: 0, packets_received: 0,
    audio_context: 'running', can_playback: true })
  h.getStats.mockResolvedValue(report())
  await vi.advanceTimersByTimeAsync(10_000)
  expect(h.sent.at(-1)).toEqual({ audio_context: 'running', can_playback: true })
})

it('sends audio state changes promptly and coalesces changes within five seconds', async () => {
  const h = harness()
  await vi.advanceTimersByTimeAsync(6000)
  h.setCanPlayback(false)
  h.state('suspended')
  await vi.advanceTimersByTimeAsync(0)
  expect(h.sent.at(-1)).toEqual({ audio_context: 'suspended', can_playback: false })
  expect(h.sent).toHaveLength(2)
  h.state('running')
  await vi.advanceTimersByTimeAsync(4999)
  expect(h.sent).toHaveLength(2)
  await vi.advanceTimersByTimeAsync(1)
  expect(h.sent).toHaveLength(3)
  expect(h.sent.at(-1)?.audio_context).toBe('running')
})

it('continues when stats or RPC are unavailable, including no subscribed track', async () => {
  const h = harness()
  await vi.advanceTimersByTimeAsync(0)
  h.getStats.mockRejectedValue(new Error('unsupported'))
  h.send.mockRejectedValue(new Error('old agent has no stats RPC'))
  await vi.advanceTimersByTimeAsync(10_000)
  expect(h.send).toHaveBeenLastCalledWith({ audio_context: 'running', can_playback: true })
  h.setTrack(undefined)
  await vi.advanceTimersByTimeAsync(10_000)
  expect(h.send).toHaveBeenCalledTimes(3)
})

it('never sends outside live, after stop, or from a stale in-flight read', async () => {
  const h = harness()
  h.setLive(false) // initial getStats has not resolved yet
  await vi.advanceTimersByTimeAsync(10_000)
  expect(h.sent).toEqual([])
  h.setLive(true)
  await vi.advanceTimersByTimeAsync(10_000)
  expect(h.sent).toHaveLength(1)
  let resolve!: (value: RTCStatsReport) => void
  h.getStats.mockReturnValue(new Promise(done => { resolve = done }))
  await vi.advanceTimersByTimeAsync(10_000)
  h.stop()
  resolve(report({ packetsReceived: 999 }))
  h.state('suspended')
  await vi.advanceTimersByTimeAsync(30_000)
  expect(h.sent).toHaveLength(1)
})

it('discards an in-flight result if its track has been replaced', async () => {
  const h = harness()
  await vi.advanceTimersByTimeAsync(0)
  let resolve!: (value: RTCStatsReport) => void
  h.getStats.mockReturnValueOnce(new Promise(done => { resolve = done }))
  await vi.advanceTimersByTimeAsync(10_000)
  h.setTrack({ receiver: { getStats: h.getStats } })
  resolve(report({ packetsReceived: 999 }))
  await vi.advanceTimersByTimeAsync(0)
  expect(h.sent).toHaveLength(1)
})

it('caps one room at 200 samples', async () => {
  const h = harness()
  await vi.advanceTimersByTimeAsync(2_100_000)
  expect(h.sent).toHaveLength(200)
})
