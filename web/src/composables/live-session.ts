import { useInterval } from 'quasar'
import {
  ConnectionState,
  ParticipantKind,
  Room,
  RoomEvent,
  Track,
  type RemoteParticipant,
} from 'livekit-client'
import { computed, onBeforeUnmount, ref, shallowRef } from 'vue'

import { i18n } from '@/i18n'
import { api } from '@/api/client'
import { describeError } from '@/api/errors'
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

/** One live interview: the LiveKit room, speaking indicators, captions and agent controls. */
export function useLiveSession(sessionId: () => string) {
  const phase = ref<LivePhase>('idle')
  const error = ref('')
  const agentSpeaking = ref(false)
  const userSpeaking = ref(false)
  const micEnabled = ref(false)
  const micPending = ref(false) // the browser is asking for microphone access
  const captions = ref<Caption[]>([])
  const liveHint = shallowRef<LiveHint>()
  const elapsedS = ref(0)
  const endedByTimer = ref(false)
  const room = shallowRef<Room | null>(null)
  const audioElements: HTMLMediaElement[] = []
  let startedAt: number | null = null

  const { registerInterval, removeInterval } = useInterval()

  const busy = computed(() => phase.value === 'connecting')

  function agentParticipant(): RemoteParticipant | undefined {
    return [...(room.value?.remoteParticipants.values() ?? [])].find(
      (p) => p.kind === ParticipantKind.AGENT,
    )
  }

  function bind(r: Room): void {
    r.on(RoomEvent.TrackSubscribed, (track) => {
      if (track.kind === Track.Kind.Audio) {
        const el = track.attach()
        document.body.appendChild(el)
        audioElements.push(el)
      }
    })
    r.on(RoomEvent.ActiveSpeakersChanged, (speakers) => {
      agentSpeaking.value = speakers.some((s) => s.kind === ParticipantKind.AGENT)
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
    phase.value = 'connecting'
    error.value = ''
    const { data, error: err, response } = await api.POST('/api/sessions/{session_id}/token', {
      params: { path: { session_id: sessionId() } },
    })
    if (!data) {
      error.value =
        response.status === 409
          ? i18n.global.t('session.closed')
          : describeError(err, i18n.global.t('session.accessFailed'))
      phase.value = response.status === 409 ? 'ended' : 'idle'
      return
    }
    try {
      await disconnectRoom()
      const next = new Room({ adaptiveStream: true, dynacast: true })
      bind(next)
      room.value = next
      await next.connect(data.url, data.token)
      await next.startAudio()
      phase.value = 'live'
      // The interview clock on the server never stops, so neither does ours: it counts from the
      // first connection, also across drops.
      startedAt ??= Date.now()
      registerInterval(() => {
        elapsedS.value = Math.floor((Date.now() - (startedAt ?? Date.now())) / 1000)
      }, 1000)
    } catch (e) {
      error.value = describeError(e, i18n.global.t('session.connectionFailed'))
      await disconnectRoom()
      phase.value = 'idle'
      return
    }
    // The room is up before the microphone is: the permission prompt can wait on the user,
    // and a refusal must not drop the connection (the candidate can fix it and retry).
    await setMic(true)
  }

  async function setMic(enabled: boolean): Promise<void> {
    micPending.value = enabled
    try {
      await room.value?.localParticipant.setMicrophoneEnabled(enabled)
      micEnabled.value = enabled
      error.value = ''
    } catch (e) {
      micEnabled.value = false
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

  async function disconnectRoom(): Promise<void> {
    removeInterval()
    const current = room.value
    room.value = null
    liveHint.value = undefined
    for (const el of audioElements.splice(0)) {
      el.remove()
    }
    if (current && current.state !== ConnectionState.Disconnected) {
      await current.disconnect()
    }
  }

  // Leaving the page drops the connection; the reconnect window protects the interview.
  onBeforeUnmount(() => {
    void disconnectRoom()
  })

  return {
    phase,
    error,
    agentSpeaking,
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
