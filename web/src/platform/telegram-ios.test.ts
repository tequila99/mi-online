import { emitEvent, mockTelegramEnv } from '@tma.js/bridge'
import { expect, it } from 'vitest'

import { createTelegramPlatform } from './telegram'

// Separate file: the SDK main button is a module singleton and would keep the Android color.
it('identifies iOS, keeps the main button color and opens a browser synchronously with the SDK', async () => {
  const events: string[] = []
  const setups: Record<string, unknown>[] = []
  mockTelegramEnv({
    launchParams: new URLSearchParams({
      tgWebAppData: 'auth_date=1800000000&hash=signed&signature=test',
      tgWebAppVersion: '8.0',
      tgWebAppPlatform: 'ios',
      tgWebAppThemeParams: '{}',
    }),
    onEvent(event) {
      events.push(event.name)
      if (event.name === 'web_app_setup_main_button') setups.push(event.params as Record<string, unknown>)
      if (event.name === 'web_app_request_viewport') {
        emitEvent('viewport_changed', { height: 720, width: 390, is_expanded: true, is_state_stable: true })
      }
    },
  })
  const platform = await createTelegramPlatform()
  expect(platform.isIOS).toBe(true)
  platform.primaryAction.set({ label: 'A', enabled: true, onClick: () => {} })
  await Promise.resolve()
  platform.primaryAction.set({ label: 'B', enabled: true, onClick: () => {} })
  await Promise.resolve()
  expect(setups.map((setup) => setup.text)).toEqual(['A', 'B'])
  expect(setups.every((setup) => !('color' in setup))).toBe(true)
  platform.openExternal('https://example.test/#/ticket?t=secret')
  expect(events).toContain('web_app_open_link')
})
