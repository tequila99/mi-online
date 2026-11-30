import { useQuasar } from 'quasar'
import { inject, shallowRef, type InjectionKey, type ShallowRef } from 'vue'

import { i18n } from '@/i18n'
import { api, type Schemas } from '@/api/client'
import { useNotify } from '@/composables/useHaptics'

export const removedResumeKey: InjectionKey<ShallowRef<string | null>> = Symbol('removed resume')

export function useResumeDeletion(onDeleted: (id: string) => void) {
  const quasar = useQuasar()
  const notify = useNotify()
  const removedResume = inject(removedResumeKey)
  const deleting = shallowRef<string | null>(null)

  function confirmDelete(cv: Schemas['CVSummary']): void {
    if (deleting.value) return
    deleting.value = cv.cv_id
    quasar.dialog({
      class: 'app-confirm-dialog',
      title: i18n.global.t('resumes.confirmDelete'),
      message: cv.title,
      cancel: { label: i18n.global.t('common.cancel'), flat: true, noCaps: true },
      ok: { label: i18n.global.t('common.delete'), color: 'negative', unelevated: true, noCaps: true },
    }).onOk(() => {
      void remove(cv.cv_id)
    }).onCancel(() => {
      deleting.value = null
    })
  }

  async function remove(id: string): Promise<void> {
    try {
      const { response } = await api.DELETE('/api/cv/{cv_id}', { params: { path: { cv_id: id } } })
      if (!response.ok && response.status !== 404) throw new Error('Could not delete resume')
      if (removedResume) removedResume.value = id
      onDeleted(id)
    } catch {
      notify({ type: 'negative', message: i18n.global.t('resumes.deleteFailed') })
    } finally {
      deleting.value = null
    }
  }

  return { deleting, confirmDelete }
}
