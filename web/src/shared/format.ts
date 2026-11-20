import { i18n } from '@/i18n'

export function formatDateTime(iso: string): string {
  return i18n.global.d(new Date(iso), 'dateTime')
}

/** 125 -> "2:05" */
export function formatClock(totalSeconds: number): string {
  const s = Math.max(0, Math.round(totalSeconds))
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`
}

export function reportStatusLabel(status: string): string {
  const { t, te } = i18n.global
  const key = `reports.${status}`
  return te(key) ? t(key) : status
}
