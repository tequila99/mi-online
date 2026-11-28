import { onScopeDispose, shallowRef, watch } from 'vue'

import { api, type Schemas } from '@/api/client'

const PAGE_SIZE = 24
export type InterviewHistoryItem = Schemas['InterviewHistoryItem']

export function useInterviewHistory() {
  const search = shallowRef<string | null>('')
  const items = shallowRef<readonly InterviewHistoryItem[]>([])
  const failed = shallowRef(false)
  const loaded = shallowRef(false)
  const scrollKey = shallowRef(0)
  let before: string | undefined
  let request: AbortController | undefined
  let finished = false

  watch(search, () => {
    request?.abort()
    items.value = []
    before = undefined
    finished = false
    failed.value = false
    loaded.value = false
    scrollKey.value++
    window.scrollTo(0, 0)
  }, { flush: 'sync' })

  onScopeDispose(() => request?.abort())

  async function load(_index: number, done: (stop?: boolean) => void): Promise<void> {
    if (finished) {
      done(true)
      return
    }
    const controller = new AbortController()
    request = controller
    try {
      const { data } = await api.GET('/api/sessions/history', {
        params: { query: { limit: PAGE_SIZE, ...(before ? { before } : {}), q: search.value?.trim() ?? "" } },
        signal: controller.signal,
      })
      if (controller.signal.aborted) return
      if (!data) throw new Error('History request failed')
      items.value = [...items.value, ...data.items]
      before = data.next_cursor ?? undefined
      finished = !before
      loaded.value = true
    } catch {
      if (!controller.signal.aborted) failed.value = true
    } finally {
      if (!controller.signal.aborted) done(finished || failed.value)
    }
  }

  function remove(): void {
    // Reload from the beginning: the deleted row may have been the server's cursor.
    request?.abort()
    items.value = []
    before = undefined
    finished = false
    failed.value = false
    loaded.value = false
    scrollKey.value++
  }

  function retry(): void {
    failed.value = false
    scrollKey.value++
  }

  return { search, items, failed, loaded, scrollKey, load, retry, remove }
}
