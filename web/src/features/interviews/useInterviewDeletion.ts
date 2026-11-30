import { useQuasar } from 'quasar'
import { shallowRef } from 'vue'

import { api } from '@/api/client'
import { useNotify } from '@/composables/useHaptics'
import { i18n } from '@/i18n'
import { useProfileStore } from '@/stores/profile'
import type { InterviewHistoryItem } from './useInterviewHistory'

export function useInterviewDeletion(onDeleted: () => void) {
  const quasar = useQuasar()
  const notify = useNotify()
  const deleting = shallowRef<string | null>(null)

  function confirmDelete(interview: InterviewHistoryItem): void {
    if (deleting.value) return
    deleting.value = interview.session_id
    let confirmed = false
    quasar.dialog({
      class: 'app-confirm-dialog',
      title: i18n.global.t('interviews.confirmDelete'),
      message: interview.config.title ?? interview.config.scope.join(', '),
      cancel: { label: i18n.global.t('common.cancel'), flat: true, noCaps: true },
      ok: { label: i18n.global.t('common.delete'), color: 'negative', unelevated: true, noCaps: true },
    }).onOk(() => {
      confirmed = true
      void remove(interview.session_id)
    }).onDismiss(() => {
      if (!confirmed) deleting.value = null
    })
  }

  async function remove(id: string): Promise<void> {
    try {
      const { response } = await api.DELETE('/api/sessions/{session_id}', {
        params: { path: { session_id: id } },
      })
      if (!response.ok && response.status !== 404) throw new Error('Could not delete interview')
      onDeleted()
      await useProfileStore().refresh()
    } catch {
      notify({ type: 'negative', message: i18n.global.t('interviews.deleteFailed') })
    } finally {
      deleting.value = null
    }
  }

  return { deleting, confirmDelete }
}
