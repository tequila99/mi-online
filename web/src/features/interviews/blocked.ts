import type { Schemas } from '@/api/client'
import { i18n } from '@/i18n'

export function isBlockedError(error: unknown): error is Schemas['UserBlockedResponse'] {
  return typeof error === 'object' && error !== null && 'code' in error &&
    error.code === 'user_blocked' && 'reason' in error &&
    (error.reason === null || typeof error.reason === 'string') && 'until' in error &&
    (error.until === null || (typeof error.until === 'string' && Number.isFinite(Date.parse(error.until))))
}

export function blockedMessage(error: Schemas['UserBlockedResponse']): string {
  const t = i18n.global.t
  const duration = error.until
    ? t('blocked.until', {
      date: new Intl.DateTimeFormat(i18n.global.locale.value, {
        dateStyle: 'medium', timeStyle: 'short',
      }).format(new Date(error.until)),
    })
    : t('blocked.indefinite')
  return [t('blocked.message'), error.reason, duration].filter(Boolean).join(' ')
}
