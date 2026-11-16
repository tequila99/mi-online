import { describe, expect, it } from 'vitest'

import { detectPlatform } from '.'

describe('detectPlatform', () => {
  it('returns the browser adapter until Telegram support lands', () => {
    const platform = detectPlatform()
    expect(platform.kind).toBe('browser')
    expect(() => platform.ready()).not.toThrow()
  })
})
