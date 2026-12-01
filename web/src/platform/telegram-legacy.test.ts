import { emitEvent, mockTelegramEnv } from '@tma.js/bridge'
import { expect, it } from 'vitest'

import { createPlatform } from '.'

it('keeps Telegram 6.0 usable without native Back, swipes or haptics', async () => {
  const events: string[] = []
  mockTelegramEnv({
    launchParams: new URLSearchParams({
      tgWebAppData: 'auth_date=1800000000&hash=signed&signature=test',
      tgWebAppVersion: '6.0',
      tgWebAppPlatform: 'android',
      tgWebAppThemeParams: '{}',
    }),
    onEvent(event) {
      events.push(event.name)
      if (event.name === 'web_app_request_viewport') {
        emitEvent('viewport_changed', { height: 720, width: 390, is_expanded: true, is_state_stable: true })
      }
    },
  })
  const platform = await createPlatform()
  expect(platform.kind).toBe('telegram')
  expect(platform.backButton.available).toBe(false)
  platform.backButton.show(() => {})()
  platform.guardClosing(true)
  platform.haptics.impact('light')
  platform.setChromeColors('#ffffff', '#ffffff')
  expect(events).not.toContain('web_app_setup_back_button')
  expect(events).not.toContain('web_app_setup_swipe_behavior')
  expect(events).not.toContain('web_app_trigger_haptic_feedback')
})
