import { i18n } from '@/i18n'

/** A readable message from an API error body ({detail}) or a thrown value. */
export function describeError(error: unknown, fallback = i18n.global.t('common.genericError')): string {
  if (typeof error === 'string' && error) {
    return error
  }
  if (error instanceof Error && error.message) {
    return error.message
  }
  if (typeof error === 'object' && error !== null && 'detail' in error) {
    const detail = (error as { detail: unknown }).detail
    if (typeof detail === 'string') {
      return detail
    }
    if (Array.isArray(detail)) {
      // FastAPI validation errors: [{loc, msg, ...}]
      return detail
        .map((d: unknown) =>
          typeof d === 'object' && d !== null && 'msg' in d ? String((d as { msg: unknown }).msg) : '',
        )
        .filter(Boolean)
        .join('; ') || fallback
    }
  }
  return fallback
}
