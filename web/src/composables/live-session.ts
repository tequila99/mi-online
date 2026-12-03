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

  const { registerInterval, removeInterval } = useInterval()

  const busy = computed(() => phase.value === 'connecting')

  function agentParticipant(): RemoteParticipant | undefined {
    return [...(room.value?.remoteParticipants.values() ?? [])].find(
      (p) => p.kind === ParticipantKind.AGENT,
    )
  }

  function bind(r: Room): void {
    r.on(RoomEvent.AudioPlaybackStatusChanged, () => {
      if (platform.kind === 'telegram') needsAudioUnlock.value = !r.canPlaybackAudio
    })
    r.on(RoomEvent.MediaDevicesError, () => {
      if (platform.kind === 'telegram') fallback.value = 'device-error'
    })
    r.on(RoomEvent.TrackSubscribed, (track, _, participant) => {
      if (track.kind === Track.Kind.Audio) {
        if (participant.kind === ParticipantKind.AGENT) attachMeter('agent', track.mediaStreamTrack)
        if (track instanceof RemoteAudioTrack && participant.kind === ParticipantKind.AGENT) {
          agentTracks.add(track)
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
    r.on(RoomEvent.Reconnecting, () => {
      liveHint.value = undefined
      phase.value = 'reconnecting'
    })
    r.on(RoomEvent.Reconnected, () => {
      phase.value = 'live'
    })
    r.on(RoomEvent.Disconnected, () => {
      cancelAnimationFrame(meterFrame)
      meterFrame = 0
      clearMeter('agent')
      clearMeter('user')
      agentSpeaking.value = false
      userSpeaking.value = false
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

  async function connect(): Promise<void> {
    if (busy.value || phase.value === 'live') {
      return
    }
    hasAgentSpoken.value = false
    // Create/resume from the Connect gesture, before awaiting network or microphone prompts.
    if (!meterContext) {
      try {
        meterContext = new AudioContext()
        void meterContext.resume().catch(() => undefined)
      } catch { /* Audio analysis is optional on unsupported browsers. */ }
    }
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
    const { data, error: err, response } = await api.POST('/api/sessions/{session_id}/token', {
      params: { path: { session_id: sessionId() } },
    })
    if (disposed) return
    if (!data) {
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
      error.value =
        response.status === 409
          ? i18n.global.t('session.closed')
          : describeError(err, i18n.global.t('session.accessFailed'))
      phase.value = response.status === 409 ? 'ended' : 'idle'
      return
    }
    void useProfileStore().refresh()
    try {
      await disconnectRoom(true)
      if (!meterFrame) meterFrame = requestAnimationFrame(readMeters)
      const next = new Room({ adaptiveStream: true, dynacast: true, webAudioMix: meterContext ? { audioContext: meterContext } : false })
      bind(next)
      room.value = next
      await next.connect(data.url, data.token)
      if (disposed) { await disconnectRoom(); return }
      try {
        if (platform.kind === 'telegram') await audioAttempt(() => next.startAudio())
        else await next.startAudio()
      } catch {
        if (platform.kind !== 'telegram') throw new Error('Audio playback failed')
        needsAudioUnlock.value = true
      }
      if (disposed) return
      if (platform.kind === 'telegram' && !next.canPlaybackAudio) needsAudioUnlock.value = true
      phase.value = 'live'
      // The interview clock on the server never stops, so neither does ours: it counts from the
      // first connection, also across drops.
      startedAt ??= Date.now()
      registerInterval(() => {
        elapsedS.value = Math.floor((Date.now() - (startedAt ?? Date.now())) / 1000)
      }, 1000)
    } catch (e) {
      if (platform.kind === 'telegram') fallback.value = 'device-error'
      error.value = describeError(e, i18n.global.t('session.connectionFailed'))
      await disconnectRoom()
      phase.value = 'idle'
      return
    }
    // The room is up before the microphone is: the permission prompt can wait on the user,
    // and a refusal must not drop the connection (the candidate can fix it and retry).
    await setMic(true)
  }

  async function unlockAudio(): Promise<void> {
    try {
      // Invoke both synchronously in this new gesture, before awaiting anything.
      await audioAttempt(() => Promise.all([meterContext?.resume(), room.value?.startAudio()]))
      if (disposed) return
      if (meterContext?.state !== 'running' || (room.value && !room.value.canPlaybackAudio)) {
        fallback.value = 'playback-blocked'
        needsAudioUnlock.value = false
        return
      }
      needsAudioUnlock.value = false
      if (!room.value) await connect()
    } catch {
      if (!disposed) {
        needsAudioUnlock.value = false
        fallback.value = 'playback-blocked'
      }
    }
  }

  async function setMic(enabled: boolean): Promise<void> {
    micPending.value = enabled
    try {
      await room.value?.localParticipant.setMicrophoneEnabled(enabled)
      micEnabled.value = enabled
      error.value = ''
    } catch (e) {
      micEnabled.value = false
      if (platform.kind === 'telegram') fallback.value = 'device-error'
      error.value = micDeniedHint(e) ?? describeError(e, i18n.global.t('session.micFailed'))
    } finally {
      micPending.value = false
    }
  }
  async function ask(method: 'request' | 'end', payload: string): Promise<boolean> {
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

  // Leaving the page drops the connection; the reconnect window protects the interview.
  onBeforeUnmount(() => {
    disposed = true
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
