import { useQuasar, type QNotifyCreateOptions } from 'quasar'

import { usePlatform } from './platform'

export function useHaptics() {
  return usePlatform().haptics
}

export function useNotify() {
  const quasar = useQuasar()
  const haptics = useHaptics()
  return (options: QNotifyCreateOptions) => {
    if (options.type === 'negative') haptics.notify('error')
    return quasar.notify(options)
  }
}
