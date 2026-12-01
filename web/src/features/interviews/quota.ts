import type { Schemas } from '@/api/client'
import { i18n } from '@/i18n'

export const DURATION_STEP_MIN = 5

export function isQuotaError(error: unknown): error is Schemas['QuotaError'] {
  return typeof error === 'object' && error !== null &&
    'allowed_max_min' in error && typeof error.allowed_max_min === 'number' &&
    'resets_at' in error && typeof error.resets_at === 'string'
}

export function resetTime(resetsAt: string): string {
  return new Intl.DateTimeFormat(i18n.global.locale.value, { hour: '2-digit', minute: '2-digit' }).format(new Date(resetsAt))
}

export function quotaMessage(error: Schemas['QuotaError']): string {
  return error.allowed_max_min < DURATION_STEP_MIN
    ? i18n.global.t('quota.exhausted', { time: resetTime(error.resets_at) })
    : i18n.global.t('quota.tooLong', { count: error.allowed_max_min })
}
