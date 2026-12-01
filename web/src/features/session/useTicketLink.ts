import { computed, onScopeDispose, shallowRef, watch, type MaybeRefOrGetter, toValue } from 'vue'
import { api } from '@/api/client'
import { usePlatform } from '@/composables/platform'

export function useTicketLink(returnTo: MaybeRefOrGetter<string>) {
  const platform = usePlatform()
  const url = shallowRef('')
  const failed = shallowRef(false)
  const expiresAt = shallowRef(0)
  const now = shallowRef(Date.now())
  let disposed = false
  let generation = 0
  let pending = false
  async function issue(): Promise<void> {
    if (pending) return
    pending = true
    const current = generation
    const requestedAt = Date.now()
    try {
      const { data } = await api.POST('/api/auth/ticket', { body: { return_to: toValue(returnTo) } })
      if (!data) throw new Error('Ticket unavailable')
      if (!disposed && current === generation) {
        url.value = data.url
        expiresAt.value = requestedAt + data.expires_in * 1000
        failed.value = false
      }
    } catch { if (!disposed && current === generation) failed.value = true }
    finally {
      pending = false
      if (!disposed && current !== generation) void issue()
    }
  }
  watch(() => toValue(returnTo), () => {
    generation++
    url.value = ''
    void issue()
  }, { immediate: true })
  const renewal = setInterval(() => { void issue() }, 45000)
  const clock = setInterval(() => { now.value = Date.now() }, 1000)
  const ready = computed(() => !!url.value && now.value < expiresAt.value)
  onScopeDispose(() => { disposed = true; clearInterval(renewal); clearInterval(clock) })
  function open(): void {
    // No await here: Telegram must receive openLink in the click gesture.
    if (!url.value || Date.now() >= expiresAt.value) return
    platform.openExternal(url.value)
    // The link is single-use: a second tap must not reopen a ticket the browser may have redeemed.
    generation++
    url.value = ''
    void issue()
  }
  return { ready, failed, open, retry: issue }
}
