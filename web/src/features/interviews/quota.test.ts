import { describe, expect, it } from 'vitest'
import { i18n } from '@/i18n'
import { isQuotaError, quotaMessage, resetTime } from './quota'

describe('quota messages', () => {
  it('distinguishes the quota response from an already closed interview', () => {
    expect(isQuotaError({ detail: 'session is completed' })).toBe(false)
    expect(isQuotaError({ detail: 'exceeded', allowed_max_min: 0, resets_at: '2026-12-01T00:00:00Z' })).toBe(true)
  })
  it('uses the local time and locale for the reset time', () => {
    i18n.global.locale.value = 'ru-RU'
    const date = '2026-12-01T00:00:00Z'
    const time = new Intl.DateTimeFormat('ru-RU', { hour: '2-digit', minute: '2-digit' }).format(new Date(date))
    expect(resetTime(date)).toBe(time)
    expect(quotaMessage({ detail: '', allowed_max_min: 0, remaining_today_min: 3, resets_at: date })).toContain(time)
    expect(quotaMessage({ detail: '', allowed_max_min: 5, remaining_today_min: 8, resets_at: date })).toContain('5')
  })
})
