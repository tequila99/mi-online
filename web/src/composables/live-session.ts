import { blockedMessage, isBlockedError } from '@/features/interviews/blocked'
import { useInterval } from 'quasar'
import {
  ConnectionState,
  isBrowserSupported,
  ParticipantKind,
  Room,
  RoomEvent,
  Track,
  RemoteAudioTrack,
  type RemoteParticipant,
} from 'livekit-client'
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'

import { i18n } from '@/i18n'
import { usePlatform } from '@/composables/platform'
import { preflight, type PreflightResult } from '@/features/session/mediaPreflight'
import { speechBands } from '@/features/session/audioMeter'
import { startPlaybackStats } from '@/features/session/playbackStats'
import { api } from '@/api/client'
import { describeError } from '@/api/errors'
import { isQuotaError, quotaMessage } from '@/features/interviews/quota'
import { useProfileStore } from '@/stores/profile'
import { decodeLiveHint, type LiveHint } from '@/features/session/liveHint'
import { upsertCaption, requestPayload, type Caption, type RequestKind } from '@/features/session/captions'

export type LivePhase =
  | 'idle' // not connected yet: the start button is the user gesture audio needs
  | 'connecting'
  | 'live'
  | 'reconnecting' // LiveKit is restoring the connection by itself
  | 'dropped' // the connection is gone; the candidate can come back within the window
  | 'ended'

const TRANSCRIPTION_TOPIC = 'lk.transcription'
const RPC_TIMEOUT_MS = 5000

/** WebView audio promises can remain pending until a new gesture. */
async function audioAttempt(start: () => Promise<unknown>): Promise<void> {
  let timer: ReturnType<typeof setTimeout> | undefined
  try {
    const pending = start()
    await Promise.race([
      pending,
      new Promise<never>((_, reject) => {
        timer = setTimeout(() => reject(new Error('Audio unlock timeout')), 3000)
      }),
    ])
  } finally { clearTimeout(timer) }
}

/** One live interview: the LiveKit room, speaking indicators, captions and agent controls. */
export function useLiveSession(sessionId: () => string) {
  const platform = usePlatform()
  let disposed = false
  const fallback = shallowRef<Exclude<PreflightResult, 'ok'> | 'device-error' | null>(null)
  const needsAudioUnlock = shallowRef(false)
  const phase = ref<LivePhase>('idle')
  const error = ref('')
  const agentSpeaking = ref(false)
  const agentBands = shallowRef<readonly number[]>(Array(7).fill(0))
  const userBands = shallowRef<readonly number[]>(Array(7).fill(0))
  let meterContext: AudioContext | undefined
  let meterFrame = 0
  let lastMeterRead = 0
  type Meter = { source: MediaStreamAudioSourceNode; analyser: AnalyserNode; bins: Uint8Array<ArrayBuffer> }
  const meters: Partial<Record<'agent' | 'user', Meter>> = {}

  function clearMeter(who: 'agent' | 'user'): void {
    meters[who]?.source.disconnect()
    meters[who]?.analyser.disconnect()
    delete meters[who]
    if (who === 'agent') agentBands.value = Array(7).fill(0)
    else userBands.value = Array(7).fill(0)
  }

  function attachMeter(who: 'agent' | 'user', track: MediaStreamTrack): void {
    clearMeter(who)
    if (!meterContext) return
    try {
      const source = meterContext.createMediaStreamSource(new MediaStream([track]))
      const analyser = meterContext.createAnalyser()
      analyser.fftSize = 512
      analyser.smoothingTimeConstant = 0.55
      analyser.minDecibels = -85
      analyser.maxDecibels = -20
      source.connect(analyser)
      meters[who] = { source, analyser, bins: new Uint8Array(analyser.frequencyBinCount) }
    } catch {
      // Unsupported analysis must never prevent listening or microphone capture.
    }
  }

  function readMeters(now: number): void {
    if (now - lastMeterRead >= 50) {
      lastMeterRead = now
      for (const who of ['agent', 'user'] as const) {
        const meter = meters[who]
        const bands = meter ? speechBands(meter.analyser, meter.bins) : Array(7).fill(0)
        if (who === 'agent') {
          agentBands.value = bands
          if (Math.max(...bands) > 0.1) hasAgentSpoken.value = true
        }
        else userBands.value = micEnabled.value ? bands : Array(7).fill(0)
      }
    }
    meterFrame = requestAnimationFrame(readMeters)
  }

  const hasAgentSpoken = shallowRef(false)
  const userSpeaking = ref(false)
  const micEnabled = ref(false)
  const micPending = ref(false) // the browser is asking for microphone access
  const captions = ref<Caption[]>([])
  const liveHint = shallowRef<LiveHint>()
  const elapsedS = ref(0)
  const endedByTimer = ref(false)
  const closedWhileAway = ref(false) // the interview was over by the time the candidate came back
  const room = shallowRef<Room | null>(null)
  const volumeKey = 'mockint.interviewerVolume'
  const volume = ref(100)
  try {
    const saved = localStorage.getItem(volumeKey)
    if (saved && /^\d{1,3}$/.test(saved) && Number(saved) <= 100) volume.value = Number(saved)
  } catch { /* Storage is optional. */ }
  const agentTracks = new Set<RemoteAudioTrack>()
  watch(volume, (value) => {
    for (const track of agentTracks) track.setVolume(value / 100)
    try { localStorage.setItem(volumeKey, String(value)) } catch { /* Storage is optional. */ }
  })
  const audioElements = new Map<Track, HTMLMediaElement>()
  let startedAt: number | null = null
  let clockFrozen = false // the server holds the interview clock while the candidate is away
  let supportsHandshake = false
  let micSettled = false
  let readySent = false
  let stopPlaybackStats: (() => void) | undefined

  const { registerInterval, removeInterval } = useInterval()

  const busy = computed(() => phase.value === 'connecting')
  let rejoining = false

  function isCurrentRoom(current: Room | null): boolean {
    return !disposed && phase.value !== 'ended' && room.value === current
  }

  async function markReady(): Promise<void> {
    const current = room.value
    if (!current || !isCurrentRoom(current) || readySent || !micSettled || needsAudioUnlock.value
      || !current.canPlaybackAudio || (meterContext && meterContext.state !== 'running')) return
    readySent = true
    if (supportsHandshake) {
      try {
        await current.localParticipant.setAttributes({
          'mockint.ready': '1',
          'mockint.ready_info': JSON.stringify({ audio: 'running', mic: micEnabled.value ? 'enabled' : 'denied' }),
        })
      } catch {
        // Let the next playback/audio event retry instead of waiting out the server timeout.
        if (room.value === current) readySent = false
        return
      }
    }
    if (!isCurrentRoom(current)) return
    startClock()
  }

  function startClock(): void {
    // Keep the first start across reconnects, and restore the interval for each new room.
    startedAt ??= Date.now()
    if (clockFrozen) return
    registerInterval(() => {
      elapsedS.value = Math.floor((Date.now() - (startedAt ?? Date.now())) / 1000)
    }, 1000)
  }

  // The server greets after readiness or its own timeout: the first agent speech starts the
  // clock even if this client never managed to signal readiness.
  watch(hasAgentSpoken, (spoken) => {
    if (spoken && phase.value === 'live') startClock()
  })

  function agentParticipant(): RemoteParticipant | undefined {
    return [...(room.value?.remoteParticipants.values() ?? [])].find(
      (p) => p.kind === ParticipantKind.AGENT,
    )
  }

  /** The agent publishes the interview clock as an attribute; follow it when it is there. */
  function applyServerClock(participant: { kind?: ParticipantKind; attributes?: Record<string, string> }): void {
    if (participant.kind !== ParticipantKind.AGENT) return
    const raw = participant.attributes?.['mockint.clock']
    if (!raw) return
    let clock: { elapsed_s?: unknown; frozen?: unknown }
    try { clock = JSON.parse(raw) } catch { return }
    if (typeof clock.elapsed_s !== 'number' || !Number.isFinite(clock.elapsed_s) || clock.elapsed_s < 0) return
    startedAt = Date.now() - clock.elapsed_s * 1000
    clockFrozen = clock.frozen === true
    elapsedS.value = Math.floor(clock.elapsed_s)
    if (clockFrozen) removeInterval()
    // The server already decided time runs, so the screen follows even without our ready.
    else if (phase.value === 'live') startClock()
  }

  function bind(r: Room): void {
    r.on(RoomEvent.AudioPlaybackStatusChanged, () => {
      if (!isCurrentRoom(r)) return
      needsAudioUnlock.value = !r.canPlaybackAudio
      if (r.canPlaybackAudio) void markReady()
    })
    r.on(RoomEvent.MediaDevicesError, () => {
      if (platform.kind === 'telegram') fallback.value = 'device-error'
    })
    r.on(RoomEvent.TrackSubscribed, (track, _, participant) => {
      if (track.kind === Track.Kind.Audio) {
        if (participant.kind === ParticipantKind.AGENT) attachMeter('agent', track.mediaStreamTrack)
        if (track instanceof RemoteAudioTrack && participant.kind === ParticipantKind.AGENT) {
          agentTracks.add(track)
          if (isCurrentRoom(r) && phase.value === 'live') restartPlaybackStats(r)
          track.setVolume(volume.value / 100)
        }
        const el = track.attach()
        document.body.appendChild(el)
        audioElements.set(track, el)
      }
    })
    r.on(RoomEvent.TrackUnsubscribed, (track, _, participant) => {
      if (track instanceof RemoteAudioTrack) agentTracks.delete(track)
      const el = audioElements.get(track)
      if (el) {
        track.detach(el)
        el.remove()
        audioElements.delete(track)
      }
      if (track.kind === Track.Kind.Audio && participant.kind === ParticipantKind.AGENT) clearMeter('agent')
    })
    r.on(RoomEvent.LocalTrackPublished, (publication) => {
      if (publication.track?.kind === Track.Kind.Audio) attachMeter('user', publication.track.mediaStreamTrack)
    })
    r.on(RoomEvent.LocalTrackUnpublished, (publication) => {
      if (publication.kind === Track.Kind.Audio) clearMeter('user')
    })
    r.on(RoomEvent.ActiveSpeakersChanged, (speakers) => {
      agentSpeaking.value = speakers.some((s) => s.kind === ParticipantKind.AGENT)
      if (agentSpeaking.value) hasAgentSpoken.value = true
      userSpeaking.value = speakers.some((s) => s.identity === r.localParticipant.identity)
    })
    r.on(RoomEvent.DataReceived, (payload, participant, _, topic) => {
      if (participant?.kind !== ParticipantKind.AGENT) return
      if (topic === 'mockint.ended' && new TextDecoder().decode(payload) === 'timer') {
        phase.value = 'ended'
        endedByTimer.value = true
        return
      }
      if (topic !== 'mockint.hint') return
      const message = decodeLiveHint(payload)
      if (message) liveHint.value = message
    })
    r.on(RoomEvent.ParticipantAttributesChanged, (changed, participant) => {
      if (isCurrentRoom(r) && 'mockint.clock' in changed) applyServerClock(participant)
    })
    r.on(RoomEvent.Reconnecting, () => {
      if (!isCurrentRoom(r)) return
      liveHint.value = undefined
      phase.value = 'reconnecting'
    })
    r.on(RoomEvent.Reconnected, () => {
      if (!isCurrentRoom(r)) return
      phase.value = 'live'
    })
    r.on(RoomEvent.Disconnected, () => {
      if (!isCurrentRoom(r)) return
      cancelAnimationFrame(meterFrame)
      meterFrame = 0
      clearMeter('agent')
      clearMeter('user')
      agentSpeaking.value = false
      userSpeaking.value = false
      removeInterval() // the client clock stands still until the candidate is back
      // A deliberate end sets `ended` first; anything else is a drop the candidate can undo.
      if (phase.value !== 'ended') {
        phase.value = 'dropped'
      }
    })
    r.registerTextStreamHandler(TRANSCRIPTION_TOPIC, async (reader, participant) => {
      const attributes = reader.info.attributes ?? {}
      const id = attributes['lk.segment_id'] ?? reader.info.id
      if (participant.identity === r.localParticipant.identity) {
        await reader.readAll().catch(() => undefined)
        return
      }
      let text = ''
      for await (const chunk of reader) {
        text += chunk
        captions.value = upsertCaption(captions.value, { id, who: 'interviewer', text, final: false })
      }
      captions.value = upsertCaption(captions.value, { id, who: 'interviewer', text, final: true })
    })
  }

  function restartPlaybackStats(current: Room): void {
    stopPlaybackStats?.()
    stopPlaybackStats = startPlaybackStats({
      track: () => agentTracks.values().next().value,
      isLive: () => isCurrentRoom(current) && phase.value === 'live',
      canPlayback: () => current.canPlaybackAudio,
      context: meterContext,
      send: (stats) => ask('stats', JSON.stringify(stats)),
    })
  }

  /** Join from a user gesture. */
  const connect = (): Promise<void> => join('join')

  /**
   * Come back after a drop without a gesture. A failure here is not an error: the candidate
   * is still away and the next attempt follows, so the phase stays `dropped`.
   */
  const rejoin = (): Promise<void> => join('rejoin')

  async function join(mode: 'join' | 'rejoin'): Promise<void> {
    const again = mode === 'rejoin'
    if (rejoining || (again ? phase.value !== 'dropped' : busy.value || phase.value === 'live')) {
      return
    }
    if (!again) hasAgentSpoken.value = false
    // Create/resume from the Connect gesture, before awaiting network or microphone prompts.
    if (!meterContext) {
      try {
        meterContext = new AudioContext()
        // A suspended context may start running later without a playback event: retry readiness.
        meterContext.addEventListener('statechange', () => void markReady())
        void meterContext.resume().catch(() => undefined)
      } catch { /* Audio analysis is optional on unsupported browsers. */ }
    }
    if (!again) {
      error.value = ''
      fallback.value = null
      needsAudioUnlock.value = false
      // Some Telegram desktop webviews ship without WebRTC: hand off to the browser right away.
      if (platform.kind === 'telegram' && !isBrowserSupported()) {
        fallback.value = 'device-error'
        phase.value = 'idle'
        return
      }
      phase.value = 'connecting'
      if (platform.kind === 'telegram') {
        const result = meterContext ? await preflight(meterContext) : 'playback-blocked'
        if (disposed) return
        if (result !== 'ok') {
          phase.value = 'idle'
          if (result === 'playback-blocked') needsAudioUnlock.value = true
          else fallback.value = result
          return
        }
      }
    } else {
      rejoining = true
    }
    try {
      await establish(again)
    } finally {
      rejoining = false
    }
  }

  async function establish(again: boolean): Promise<void> {
    const waiting = (): boolean => (again ? phase.value === 'dropped' : phase.value === 'connecting')
    const { data, error: err, response } = await api.POST('/api/sessions/{session_id}/token', {
      params: { path: { session_id: sessionId() } },
    }).catch(() => ({ data: undefined, error: undefined, response: undefined }))
    if (disposed || !waiting()) return
    if (!data) {
      const closed = response?.status === 409
      // While away, only a final answer ends the wait; a network or server failure is retried.
      if (again && !closed && !isBlockedError(err) && !isQuotaError(err)) return
      await disconnectRoom()
      if (isBlockedError(err)) {
        error.value = blockedMessage(err)
        phase.value = 'idle'
        return
      }
      if (isQuotaError(err)) {
        error.value = quotaMessage(err)
        phase.value = 'idle'
        await useProfileStore().refresh()
        return
      }
      if (closed && again) closedWhileAway.value = true
      else error.value = closed
        ? i18n.global.t('session.closed')
        : describeError(err, i18n.global.t('session.accessFailed'))
      phase.value = closed ? 'ended' : 'idle'
      return
    }
    void useProfileStore().refresh()
    let connectingRoom: Room | undefined
    try {
      await disconnectRoom(true)
      if (!meterFrame) meterFrame = requestAnimationFrame(readMeters)
      const next = new Room({ adaptiveStream: true, dynacast: true, webAudioMix: meterContext ? { audioContext: meterContext } : false })
      bind(next)
      connectingRoom = next
      room.value = next
      await next.connect(data.url, data.token)
      if (!isCurrentRoom(next)) return
      try {
        await next.localParticipant.setAttributes({ 'mockint.client': '2' })
        if (room.value === next) supportsHandshake = true
      } catch {
        if (room.value === next) supportsHandshake = false
      }
      if (!isCurrentRoom(next)) return
      try {
        if (platform.kind === 'telegram') await audioAttempt(() => next.startAudio())
        else await next.startAudio()
      } catch {
        if (!isCurrentRoom(next)) return
        // A WebView or browser may refuse audio without a fresh gesture: offer the button.
        needsAudioUnlock.value = true
      }
      if (!isCurrentRoom(next)) return
      if (!next.canPlaybackAudio) needsAudioUnlock.value = true
      phase.value = 'live'
      const agent = agentParticipant()
      if (agent) applyServerClock(agent)
      restartPlaybackStats(next)
    } catch (e) {
      if (!isCurrentRoom(connectingRoom ?? room.value)) return
      await disconnectRoom()
      if (again) {
        phase.value = 'dropped'
        return
      }
      if (platform.kind === 'telegram') fallback.value = 'device-error'
      error.value = describeError(e, i18n.global.t('session.connectionFailed'))
      phase.value = 'idle'
      return
    }
    // The room is up before the microphone is: the permission prompt can wait on the user,
    // and a refusal must not drop the connection (the candidate can fix it and retry).
    await setMic(true)
  }

  async function unlockAudio(): Promise<void> {
    const current = room.value
    try {
      // Invoke both synchronously in this new gesture, before awaiting anything.
      await audioAttempt(() => Promise.all([meterContext?.resume(), room.value?.startAudio()]))
      if (!isCurrentRoom(current)) return
      // Without an AudioContext only Telegram (which relies on it) counts as blocked.
      const contextBlocked = meterContext ? meterContext.state !== 'running' : platform.kind === 'telegram'
      if (contextBlocked || (room.value && !room.value.canPlaybackAudio)) {
        blockPlayback()
        return
      }
      needsAudioUnlock.value = false
      // Leave a room that LiveKit is still restoring alone: connecting again would drop it.
      if (!room.value || phase.value === 'dropped' || phase.value === 'idle') await connect()
      else await markReady()
    } catch {
      if (isCurrentRoom(current)) blockPlayback()
    }
  }

  function blockPlayback(): void {
    needsAudioUnlock.value = false
    // Only Telegram has a handoff screen; elsewhere say what happened.
    if (platform.kind === 'telegram') fallback.value = 'playback-blocked'
    else error.value = i18n.global.t('session.audioBlocked')
  }

  async function setMic(enabled: boolean): Promise<void> {
    const current = room.value
    if (!current || disposed) return
    micPending.value = enabled
    try {
      await current.localParticipant.setMicrophoneEnabled(enabled)
      if (!isCurrentRoom(current)) return
      micEnabled.value = enabled
      error.value = ''
    } catch (e) {
      if (!isCurrentRoom(current)) return
      micEnabled.value = false
      if (platform.kind === 'telegram') fallback.value = 'device-error'
      error.value = micDeniedHint(e) ?? describeError(e, i18n.global.t('session.micFailed'))
    } finally {
      if (isCurrentRoom(current)) {
        micPending.value = false
        micSettled = true
        await markReady()
      }
    }
  }
  async function ask(method: 'request' | 'end' | 'stats', payload: string): Promise<boolean> {
    const agent = agentParticipant()
    if (!room.value || !agent) {
      return false
    }
    try {
      await room.value.localParticipant.performRpc({
        destinationIdentity: agent.identity,
        method,
        payload,
        responseTimeout: RPC_TIMEOUT_MS,
      })
      return true
    } catch {
      return false
    }
  }

  const request = (kind: RequestKind): Promise<boolean> => ask('request', requestPayload(kind))

  /** Finish on purpose: the report is built right away instead of after the reconnect window. */
  async function end(): Promise<void> {
    phase.value = 'ended'
    await ask('end', '{}')
    await disconnectRoom()
  }

  async function disconnectRoom(keepMeterContext = false): Promise<void> {
    stopPlaybackStats?.()
    stopPlaybackStats = undefined
    cancelAnimationFrame(meterFrame)
    meterFrame = 0
    clearMeter('agent')
    clearMeter('user')
    if (!keepMeterContext && meterContext) {
      void meterContext.close().catch(() => undefined)
      meterContext = undefined
    }
    removeInterval()
    const current = room.value
    room.value = null
    supportsHandshake = false
    micSettled = false
    readySent = false
    liveHint.value = undefined
    agentTracks.clear()
    for (const [track, el] of audioElements) {
      track.detach(el)
      el.remove()
    }
    audioElements.clear()
    if (current && current.state !== ConnectionState.Disconnected) {
      await current.disconnect()
    }
  }

  // A locked screen or a minimized mini app drops the connection. Come back by ourselves as soon
  // as the page is visible again, and keep trying with a growing pause while it stays dropped.
  const REJOIN_BACKOFF_MS = [2000, 4000, 8000, 10000]
  let rejoinTimer: ReturnType<typeof setTimeout> | undefined
  let rejoinAttempt = 0

  const pageVisible = (): boolean => document.visibilityState !== 'hidden'

  function stopRejoin(): void {
    clearTimeout(rejoinTimer)
    rejoinTimer = undefined
    rejoinAttempt = 0
  }

  function scheduleRejoin(delay: number): void {
    clearTimeout(rejoinTimer)
    rejoinTimer = setTimeout(() => void attemptRejoin(), delay)
  }

  async function attemptRejoin(): Promise<void> {
    rejoinTimer = undefined
    if (disposed || phase.value !== 'dropped' || !pageVisible() || rejoining) return
    await rejoin()
    if (disposed || phase.value !== 'dropped' || !pageVisible()) return
    scheduleRejoin(REJOIN_BACKOFF_MS[Math.min(rejoinAttempt++, REJOIN_BACKOFF_MS.length - 1)]!)
  }

  /** The page came back (visible, online, mini app active): try at once. */
  function nudgeRejoin(): void {
    if (phase.value !== 'dropped' || !pageVisible() || rejoining) return
    rejoinAttempt = 0
    scheduleRejoin(0)
  }

  watch(phase, (value) => {
    if (value === 'dropped') {
      if (pageVisible()) scheduleRejoin(REJOIN_BACKOFF_MS[0]!)
    } else stopRejoin()
  })
  const onVisibility = (): void => { if (pageVisible()) nudgeRejoin() }
  document.addEventListener('visibilitychange', onVisibility)
  window.addEventListener('online', nudgeRejoin)
  const stopActivated = platform.onActivated(nudgeRejoin)

  // Leaving the page drops the connection; the reconnect window protects the interview.
  onBeforeUnmount(() => {
    disposed = true
    stopRejoin()
    document.removeEventListener('visibilitychange', onVisibility)
    window.removeEventListener('online', nudgeRejoin)
    stopActivated()
    void disconnectRoom()
  })

  return {
    fallback,
    needsAudioUnlock,
    unlockAudio,
    volume,
    phase,
    error,
    agentSpeaking,
    agentBands,
    userBands,
    hasAgentSpoken,
    userSpeaking,
    micEnabled,
    micPending,
    captions,
    liveHint,
    elapsedS,
    endedByTimer,
    closedWhileAway,
    connect,
    setMic,
    request,
    end,
  }
}

function micDeniedHint(e: unknown): string | null {
  const name = e instanceof Error ? e.name : ''
  if (name === 'NotAllowedError' || name === 'PermissionDeniedError') {
    return i18n.global.t('session.micDenied')
  }
  if (name === 'NotFoundError') {
    return i18n.global.t('session.micMissing')
  }
  return null
}
