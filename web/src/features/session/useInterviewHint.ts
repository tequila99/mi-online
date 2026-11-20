import { onScopeDispose, shallowRef, watch } from 'vue'

import { api, type Schemas } from '@/api/client'

export function useInterviewHint(
  sessionId: () => string,
  question: () => string,
  available: () => boolean,
) {
  const hint = shallowRef<Schemas['InterviewHint']>()
  const pending = shallowRef(false)
  const error = shallowRef<'session.hintNotReady' | 'session.hintUnavailable'>()
  let request: AbortController | undefined

  function reset(): void {
    request?.abort()
    hint.value = undefined
    pending.value = false
    error.value = undefined
  }

  watch([sessionId, question, available], reset)
  onScopeDispose(reset)

  async function load(): Promise<void> {
    if (!available() || pending.value) return
    const controller = new AbortController()
    request = controller
    pending.value = true
    error.value = undefined
    try {
      const { data, response } = await api.POST('/api/sessions/{session_id}/hint', {
        params: { path: { session_id: sessionId() } },
        signal: controller.signal,
      })
      if (controller.signal.aborted) return
      if (data) hint.value = data
      else error.value = response.status === 409 ? 'session.hintNotReady' : 'session.hintUnavailable'
    } catch {
      if (!controller.signal.aborted) error.value = 'session.hintUnavailable'
    } finally {
      if (!controller.signal.aborted) pending.value = false
    }
  }

  return { hint, pending, error, load, reset }
}
