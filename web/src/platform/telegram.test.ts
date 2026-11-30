import { afterEach, expect, it, vi } from 'vitest'
import { mockTelegramEnv } from '@tma.js/bridge'
import { createRouter, createWebHashHistory } from 'vue-router'

import { createPlatform, hasTelegramLaunch } from '.'

const raw = 'auth_date=1800000000&user=%7B%22id%22%3A42%2C%22first_name%22%3A%22Test%22%7D&hash=signed&signature=test'
const launch = new URLSearchParams({
  tgWebAppData: raw, tgWebAppVersion: '8.0', tgWebAppPlatform: 'android', tgWebAppThemeParams: '{}',
})

afterEach(() => { sessionStorage.clear(); history.replaceState(null, '', '/'); vi.restoreAllMocks() })

it('reads actual SDK storage after reload and emits ready/expand', async () => {
  const events: string[] = []
  mockTelegramEnv({ launchParams: launch, onEvent: (event) => { events.push(event.name) } })
  expect(hasTelegramLaunch()).toBe(true)
  const platform = await createPlatform()
  expect(platform.kind).toBe('telegram')
  expect(platform.initData()).toBe(raw)
  platform.ready()
  expect(events).toContain('web_app_ready')
  expect(events).toContain('web_app_expand')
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
