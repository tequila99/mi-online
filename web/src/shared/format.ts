const dateTime = new Intl.DateTimeFormat('ru', {
  day: 'numeric',
  month: 'long',
  hour: '2-digit',
  minute: '2-digit',
})

export function formatDateTime(iso: string): string {
  return dateTime.format(new Date(iso))
}

/** 125 -> "2:05" */
export function formatClock(totalSeconds: number): string {
  const s = Math.max(0, Math.round(totalSeconds))
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`
}

export const REPORT_STATUS_LABELS: Record<string, string> = {
  pending: 'В очереди',
  running: 'Оценивается',
  ready: 'Готов',
  failed: 'Не удалось',
}
