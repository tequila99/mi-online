import { onScopeDispose, shallowRef } from 'vue'

import { api } from '@/api/client'
import { readVoice } from '@/features/settings/preferences'

export function useWordingPlayback(onError: () => void) {
  const active = shallowRef<number>()
  const playing = shallowRef(false)
  const loading = shallowRef(false)
  let request: AbortController | undefined
  let audio: HTMLAudioElement | undefined
  let url: string | undefined

  function stop(): void {
    request?.abort()
    request = undefined
    audio?.pause()
    audio = undefined
    if (url) URL.revokeObjectURL(url)
    url = undefined
    active.value = undefined
    playing.value = false
    loading.value = false
  }

  async function play(player: HTMLAudioElement): Promise<void> {
    try {
      await player.play()
      if (audio === player) playing.value = !player.paused
    } catch {
      if (audio !== player) return
      stop()
      onError()
    }
  }

  async function toggle(sessionId: string, turnSeq: number): Promise<void> {
    if (active.value === turnSeq) {
      if (audio) {
        if (audio.paused) await play(audio)
        else {
          audio.pause()
          playing.value = false
        }
      }
      return
    }

    stop()
    const pending = new AbortController()
    request = pending
    active.value = turnSeq
    loading.value = true
    try {
      const voice = readVoice()
      const { data, response } = await api.GET('/api/reports/{session_id}/answers/{turn_seq}/wording-audio', {
        params: { path: { session_id: sessionId, turn_seq: turnSeq }, query: voice ? { voice } : {} },
        parseAs: 'blob' as const,
        signal: pending.signal,
      })
      if (pending.signal.aborted) return
      if (!response.ok || !data || data.size === 0) throw new Error('Audio unavailable')
      url = URL.createObjectURL(data)
      const player = new Audio(url)
      audio = player
      player.onended = () => {
        if (audio === player) stop()
      }
      player.onerror = () => {
        if (audio !== player) return
        stop()
        onError()
      }
      loading.value = false
      await play(player)
    } catch {
      if (pending.signal.aborted) return
      stop()
      onError()
    }
  }

  onScopeDispose(stop)
  return { active, playing, loading, toggle, stop }
}
