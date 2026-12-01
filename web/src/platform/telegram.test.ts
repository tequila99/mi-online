import { afterEach, expect, it, vi } from 'vitest'
import { emitEvent, mockTelegramEnv } from '@tma.js/bridge'
import { createRouter, createWebHashHistory } from 'vue-router'

import { createPlatform, hasTelegramLaunch } from '.'

const raw = 'auth_date=1800000000&user=%7B%22id%22%3A42%2C%22first_name%22%3A%22Test%22%7D&hash=signed&signature=test'
const launch = new URLSearchParams({
  tgWebAppData: raw, tgWebAppVersion: '8.0', tgWebAppPlatform: 'android', tgWebAppThemeParams: '{}',
})

afterEach(() => { sessionStorage.clear(); history.replaceState(null, '', '/'); vi.restoreAllMocks() })

it('reads actual SDK storage after reload and emits ready/expand', async () => {
  const events: string[] = []
  const setups: unknown[] = []
  mockTelegramEnv({ launchParams: launch, onEvent: (event) => {
    events.push(event.name)
    if (event.name === 'web_app_setup_main_button') setups.push(event.params)
    if (event.name === 'web_app_request_viewport') {
      emitEvent('viewport_changed', { height: 720, width: 390, is_expanded: true, is_state_stable: true })
    }
    if (event.name === 'web_app_request_safe_area') {
      emitEvent('safe_area_changed', { top: 24, bottom: 12, left: 0, right: 0 })
    }
    if (event.name === 'web_app_request_content_safe_area') {
      emitEvent('content_safe_area_changed', { top: 40, bottom: 16, left: 0, right: 0 })
    }
  } })
  expect(hasTelegramLaunch()).toBe(true)
  const platform = await createPlatform()
  expect(platform.kind).toBe('telegram')
  expect(platform.initData()).toBe(raw)
  platform.ready()
  expect(events).toContain('web_app_ready')
  expect(events).toContain('web_app_expand')
  expect(document.documentElement.style.getPropertyValue('--tg-viewport-stable-height')).toBe('720px')
  expect(document.documentElement.style.getPropertyValue('--tg-viewport-content-safe-area-inset-top')).toBe('40px')

  const onBack = vi.fn()
  const hideBack = platform.backButton.show(onBack)
  emitEvent('back_button_pressed')
  hideBack()
  emitEvent('back_button_pressed')
  expect(onBack).toHaveBeenCalledTimes(1)

  const onPrimary = vi.fn()
  platform.primaryAction.set({ label: 'Start', enabled: false, onClick: onPrimary })
  await Promise.resolve()
  emitEvent('main_button_pressed')
  expect(onPrimary).not.toHaveBeenCalled()
  platform.primaryAction.set({ label: 'Start', enabled: true, onClick: onPrimary })
  await Promise.resolve()
  emitEvent('main_button_pressed')
  platform.primaryAction.set(null)
  await Promise.resolve()
  emitEvent('main_button_pressed')
  expect(onPrimary).toHaveBeenCalledTimes(1)

  // A tab switch hides the visible button and re-shows it within one tick:
  // Telegram gets only the final state.
  const onNext = vi.fn()
  platform.primaryAction.set({ label: 'Old', enabled: true, onClick: onPrimary })
  await Promise.resolve()
  expect(setups.at(-1)).toEqual(expect.objectContaining({ text: 'Old', is_visible: true }))
  setups.length = 0
  platform.primaryAction.set(null)
  platform.primaryAction.set({ label: 'New', enabled: true, onClick: onNext })
  await Promise.resolve()
  expect(setups).toEqual([expect.objectContaining({ text: 'New', is_visible: true })])
  emitEvent('main_button_pressed')
  expect(onNext).toHaveBeenCalledTimes(1)
  expect(onPrimary).toHaveBeenCalledTimes(1)

  emitEvent('theme_changed', { theme_params: { bg_color: '#121212' } })
  expect(platform.colorScheme.value).toBe('dark')
  emitEvent('theme_changed', { theme_params: { bg_color: '#ffffff' } })
  expect(platform.colorScheme.value).toBe('light')

  events.length = 0
  platform.guardClosing(true)
  platform.guardClosing(false)
  expect(events.filter((event) => event === 'web_app_setup_closing_behavior')).toHaveLength(2)
  expect(events.filter((event) => event === 'web_app_setup_swipe_behavior')).toHaveLength(2)
})

it('preserves launch params through initial hash router redirect', async () => {
  history.replaceState(null, '', `/#${launch.toString()}`)
  // Chromium's navigation entry retains the original URL after router replaceState.
  const original = location.href
  vi.spyOn(performance, 'getEntriesByType').mockReturnValue([{ name: original } as PerformanceEntry])
  const platform = await createPlatform()
  const router = createRouter({ history: createWebHashHistory(), routes: [
    { path: '/', name: 'interviews', component: { template: '<div />' } },
    { path: '/:catchAll(.*)*', redirect: { name: 'interviews' } },
  ] })
  try {
    expect(hasTelegramLaunch()).toBe(true)
    expect(platform.initData()).toBe(raw)
    await router.push(router.options.history.location)
    expect(router.currentRoute.value.name).toBe('interviews')
    expect(platform.initData()).toBe(raw)
    expect(sessionStorage.getItem('tapps/launchParams')).toContain('tgWebAppData')
  } finally { router.options.history.destroy() }
})

it('identifies iOS and opens a browser synchronously with the SDK', async () => {
  const iosLaunch = new URLSearchParams(launch)
  iosLaunch.set('tgWebAppPlatform', 'ios')
  const events: string[] = []
  mockTelegramEnv({ launchParams: iosLaunch, onEvent: (event) => {
    events.push(event.name)
    if (event.name === 'web_app_request_viewport') emitEvent('viewport_changed', { height: 720, width: 390, is_expanded: true, is_state_stable: true })
  } })
  const { createTelegramPlatform } = await import('./telegram')
  const platform = await createTelegramPlatform()
  expect(platform.isIOS).toBe(true)
  platform.openExternal('https://example.test/#/ticket?t=secret')
  expect(events).toContain('web_app_open_link')
})
