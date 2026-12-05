/** Best-effort playback telemetry. Counters describe a window, delays are milliseconds. */
export interface PlaybackStats {
  packets_received?: number
  packets_lost?: number
  samples_received?: number
  concealed_samples?: number
  concealment_events?: number
  inserted_samples?: number
  removed_samples?: number
  jitter_ms?: number
  jitter_buffer_ms?: number
  rtt_ms?: number
  audio_context?: 'running' | 'suspended' | 'closed' | 'interrupted' | 'unknown'
  can_playback?: boolean
}

type AudioTrack = { receiver?: Pick<RTCRtpReceiver, 'getStats'> | undefined }
type InboundStats = RTCInboundRtpStreamStats & { mediaType?: string }
interface Options {
  track: () => AudioTrack | undefined
  isLive: () => boolean
  canPlayback: () => boolean
  context?: AudioContext | undefined
  send: (stats: PlaybackStats) => Promise<unknown>
}

const counters = {
  packets_received: 'packetsReceived',
  packets_lost: 'packetsLost',
  samples_received: 'totalSamplesReceived',
  concealed_samples: 'concealedSamples',
  concealment_events: 'concealmentEvents',
  inserted_samples: 'insertedSamplesForDeceleration',
  removed_samples: 'removedSamplesForAcceleration',
} as const

function finite(value: unknown): number | undefined {
  return typeof value === 'number' && Number.isFinite(value) ? value : undefined
}

/** A decrease resets a cumulative counter; late packet corrections are clamped to zero. */
function delta(current: unknown, previous: unknown): number | undefined {
  const a = finite(current), b = finite(previous)
  return a !== undefined && b !== undefined ? Math.max(0, a - b) : undefined
}

function milliseconds(value: unknown): number | undefined {
  const number = finite(value)
  return number !== undefined && number >= 0 ? number * 1000 : undefined
}

/** Owns the timer, the AudioContext listener and in-flight reads for one room. */
export function startPlaybackStats(options: Options): () => void {
  let stopped = false
  let reading = false
  let count = 0
  let lastSent = -Infinity
  let deferred: ReturnType<typeof setTimeout> | undefined
  let previous: InboundStats | undefined
  let previousTrack: AudioTrack | undefined
  let previousReceiver: AudioTrack['receiver']

  async function sample(): Promise<void> {
    if (stopped || reading || count >= 200) return
    if (!options.isLive()) {
      previous = undefined
      return
    }
    const wait = 5000 - (Date.now() - lastSent)
    if (wait > 0) {
      deferred ??= setTimeout(() => { deferred = undefined; void sample() }, wait)
      return
    }
    reading = true
    const track = options.track()
    const receiver = track?.receiver
    try {
      // Some WebViews have no receiver stats. Audio state still makes a useful sample.
      let report: RTCStatsReport | undefined
      try { report = await receiver?.getStats() } catch { /* Optional browser capability. */ }
      if (stopped || !options.isLive() || track !== options.track() || receiver !== track?.receiver) return
      let inbound: InboundStats | undefined
      report?.forEach((stat: RTCStats) => {
        if (stat.type === 'inbound-rtp') {
          const audio = stat as InboundStats
          if (audio.kind === 'audio' || audio.mediaType === 'audio') inbound = audio
        }
      })
      const stats: PlaybackStats = { can_playback: options.canPlayback() }
      const state: string | undefined = options.context?.state
      if (state) stats.audio_context = ['running', 'suspended', 'closed', 'interrupted'].includes(state)
        ? state as NonNullable<PlaybackStats['audio_context']> : 'unknown'
      if (inbound) {
        const before = track === previousTrack && receiver === previousReceiver
          && inbound.id === previous?.id ? previous : undefined
        if (before) {
          for (const [field, counter] of Object.entries(counters)) {
            const value = delta(inbound[counter], before[counter])
            if (value !== undefined) stats[field as keyof typeof counters] = value
          }
          const delay = delta(inbound.jitterBufferDelay, before.jitterBufferDelay)
          const emitted = delta(inbound.jitterBufferEmittedCount, before.jitterBufferEmittedCount)
          if (delay !== undefined && emitted) stats.jitter_buffer_ms = delay / emitted * 1000
        }
        const jitter = milliseconds(inbound.jitter)
        if (jitter !== undefined) stats.jitter_ms = jitter
        // Prefer the selected transport; receiver reports need not include ICE stats.
        const transport = report?.get(inbound.transportId ?? '') as RTCTransportStats | undefined
        let pair = report?.get(transport?.selectedCandidatePairId ?? '') as RTCIceCandidatePairStats | undefined
        if (!pair) report?.forEach((stat: RTCStats) => {
          if (stat.type !== 'candidate-pair') return
          const candidate = stat as RTCIceCandidatePairStats
          if (candidate.nominated && candidate.state === 'succeeded') pair = candidate
        })
        const rtt = milliseconds(pair?.currentRoundTripTime)
        if (rtt !== undefined) stats.rtt_ms = rtt
      }
      previous = inbound
      previousTrack = track
      previousReceiver = receiver
      lastSent = Date.now()
      count += 1
      void options.send(stats).catch(() => undefined)
    } catch { /* Diagnostics must never affect the interview. */ }
    finally { reading = false }
  }

  const onStateChange = () => { void sample() }
  const interval = setInterval(onStateChange, 10_000)
  options.context?.addEventListener('statechange', onStateChange)
  void sample()
  return () => {
    stopped = true
    clearInterval(interval)
    clearTimeout(deferred)
    options.context?.removeEventListener('statechange', onStateChange)
    previous = undefined
  }
}
