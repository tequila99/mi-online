import { mount } from '@vue/test-utils'
import { createPinia, disposePinia, setActivePinia, type Pinia } from 'pinia'
import { afterEach, expect, it, vi } from 'vitest'
import { defineComponent } from 'vue'

import { api } from '@/api/client'
import { i18n } from '@/i18n'
import { useLiveSession } from './live-session'

vi.mock('quasar', () => ({ useInterval: () => ({ registerInterval: vi.fn(), removeInterval: vi.fn() }) }))
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals() })

function mountSession(pinia: Pinia) {
  let live!: ReturnType<typeof useLiveSession>
  const wrapper = mount(defineComponent({
    setup() {
      live = useLiveSession(() => 'session')
      return () => null
    },
  }), { global: { plugins: [pinia] } })
  return { live, wrapper }
}


it.each([409, 429])('keeps a quota-denied interview unstarted for HTTP %s', async (status) => {
  const pinia = createPinia()
  setActivePinia(pinia)
  vi.stubGlobal('cancelAnimationFrame', vi.fn())
  vi.spyOn(api, 'POST').mockResolvedValue({ error: { detail: 'quota', allowed_max_min: 0, remaining_today_min: 0, resets_at: '2026-12-01T00:00:00Z' }, response: new Response(null, { status }) })
  vi.spyOn(api, 'GET').mockResolvedValue({ response: new Response(null, { status: 503 }) })
  const { live, wrapper } = mountSession(pinia)
  await live.connect()
  expect(live.phase.value).toBe('idle')
  expect(live.error.value).not.toBe(i18n.global.t('session.closed'))
  expect(live.error.value).toContain(i18n.global.t('quota.exhausted', { time: new Intl.DateTimeFormat(i18n.global.locale.value, { hour: '2-digit', minute: '2-digit' }).format(new Date('2026-12-01T00:00:00Z')) }))
  wrapper.unmount()
  disposePinia(pinia)
})

it('still treats an ordinary 409 as a closed interview', async () => {
  const pinia = createPinia()
  setActivePinia(pinia)
  vi.stubGlobal('cancelAnimationFrame', vi.fn())
  vi.spyOn(api, 'POST').mockResolvedValue({ error: { detail: 'session is completed' }, response: new Response(null, { status: 409 }) })
  const { live, wrapper } = mountSession(pinia)
  await live.connect()
  expect(live.phase.value).toBe('ended')
  expect(live.error.value).toBe(i18n.global.t('session.closed'))
  wrapper.unmount()
  disposePinia(pinia)
})
