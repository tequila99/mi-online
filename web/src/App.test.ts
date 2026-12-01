import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { Dialog, LocalStorage, Quasar } from 'quasar'
import { afterEach, expect, it, vi } from 'vitest'
import { nextTick, shallowRef } from 'vue'
import { createRouter, createMemoryHistory } from 'vue-router'

import App from './App.vue'
import { api } from '@/api/client'
import * as liveSession from '@/composables/live-session'
import { i18n } from '@/i18n'
import SessionPage from '@/pages/SessionPage.vue'
import { PLATFORM_KEY } from '@/composables/platform'
import { BrowserPlatform, type Platform } from '@/platform'

afterEach(() => { LocalStorage.remove('mockint.dark'); vi.restoreAllMocks() })

it('shows Back on a directly opened CV and replaces it with the parent route', async () => {
  const screen = { template: '<div />' }
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/', name: 'interviews', component: screen },
    { path: '/cv', name: 'resumes', component: screen },
    { path: '/cv/:id', name: 'cv', meta: { parent: 'resumes' }, component: screen },
  ] })
  let back: (() => void) | undefined
  const show = vi.fn((handler: () => void) => {
    back = handler
    return () => { back = undefined }
  })
  const platform: Platform = Object.assign(new BrowserPlatform(), {
    backButton: { available: true, show },
  })
  await router.push('/')
  const wrapper = mount(App, { global: { plugins: [Quasar, router], provide: { [PLATFORM_KEY]: platform } } })
  expect(show).not.toHaveBeenCalled()
  await router.replace('/cv/42')
  await nextTick()
  expect(back).toBeTypeOf('function')
  back?.()
  await flushPromises()
  expect(router.currentRoute.value.name).toBe('resumes')
  wrapper.unmount()
})

it('follows reactive Telegram theme unless a preference has been saved', async () => {
  const colorScheme = shallowRef<'light' | 'dark'>('light')
  const platform: Platform = Object.assign(new BrowserPlatform(), { kind: 'telegram', colorScheme })
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/', name: 'interviews', component: { template: '<div />' } },
  ] })
  await router.push('/')
  const wrapper = mount(App, { global: { plugins: [Quasar, router], provide: { [PLATFORM_KEY]: platform } } })
  expect(document.body.classList.contains('body--dark')).toBe(false)
  colorScheme.value = 'dark'
  await nextTick()
  expect(document.body.classList.contains('body--dark')).toBe(true)
  LocalStorage.set('mockint.dark', true)
  colorScheme.value = 'light'
  await nextTick()
  expect(document.body.classList.contains('body--dark')).toBe(true)
  wrapper.unmount()
})

it('protects the connecting and live session and releases protection on exit', async () => {
  vi.stubGlobal('cancelAnimationFrame', vi.fn())
  vi.spyOn(api, 'GET').mockResolvedValue({ response: new Response(null, { status: 404 }) })
  const connect = liveSession.useLiveSession
  let live: ReturnType<typeof connect> | undefined
  vi.spyOn(liveSession, 'useLiveSession').mockImplementation((id) => (live = connect(id)))

  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/', name: 'interviews', component: { template: '<div />' } },
    { path: '/session/:id', name: 'session', component: SessionPage, props: true },
  ] })
  let back: (() => void) | undefined
  const guardClosing = vi.fn()
  const platform: Platform = Object.assign(new BrowserPlatform(), {
    backButton: { available: true, show: (handler: () => void) => {
      back = handler
      return () => { back = undefined }
    } },
    guardClosing,
  })
  await router.push('/session/42')
  const wrapper = mount(App, {
    global: {
      plugins: [[Quasar, { plugins: { Dialog } }], router, createPinia(), i18n],
      provide: { [PLATFORM_KEY]: platform },
      stubs: { QLayout: { template: '<div><slot /></div>' }, QPageContainer: true },
    },
  })
  try {
    expect(guardClosing).not.toHaveBeenCalled()
    live!.phase.value = 'connecting'
    await nextTick()
    expect(guardClosing).toHaveBeenLastCalledWith(true)
    back?.()
    expect(router.currentRoute.value.name).toBe('session')
    expect(document.querySelector('.q-dialog')).toBeNull()

    live!.phase.value = 'live'
    await nextTick()
    back?.()
    back?.()
    await flushPromises()
    expect(document.querySelectorAll('.q-dialog')).toHaveLength(1)

    await router.replace('/')
    await flushPromises()
    expect(guardClosing.mock.calls).toEqual([[true], [false]])
  } finally {
    wrapper.unmount()
    vi.unstubAllGlobals()
  }
})
