import { describe, expect, it } from 'vitest'
import { i18n } from '@/i18n'
import { blockedMessage, isBlockedError } from './blocked'

describe('blocked interview response', () => {
  it('distinguishes a block from other 403 responses', () => {
    expect(isBlockedError({ detail: 'Forbidden' })).toBe(false)
    expect(isBlockedError({ code: 'user_blocked', reason: null, until: 'bad-date' })).toBe(false)
    expect(isBlockedError({ code: 'user_blocked', reason: null, until: null })).toBe(true)
  })
  it('shows reason and full date or indefinite duration in both languages', () => {
    for (const locale of ['ru-RU', 'en-US'] as const) {
      i18n.global.locale.value = locale
      const message = blockedMessage({ code: 'user_blocked', reason: '<private-looking reason>', until: '2027-01-03T12:00:00Z' })
      expect(message).toContain('<private-looking reason>')
      expect(message).toContain('2027')
      expect(blockedMessage({ code: 'user_blocked', reason: null, until: null })).toContain(i18n.global.t('blocked.indefinite'))
    }
    i18n.global.locale.value = 'ru-RU'
  })
})
