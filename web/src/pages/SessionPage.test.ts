import { mount, flushPromises } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { afterEach, expect, it, vi } from 'vitest'
import { shallowRef } from 'vue'
import { createMemoryHistory, createRouter } from 'vue-router'
import { api } from '@/api/client'
import { i18n } from '@/i18n'
import { sessionBackKey } from '@/composables/useBackButton'
import { PLATFORM_KEY } from '@/composables/platform'
import { BrowserPlatform, type Platform } from '@/platform'
import SessionPage from './SessionPage.vue'

const state = () => ({
  phase: shallowRef('idle'), fallback: shallowRef<string | null>(null), needsAudioUnlock: shallowRef(false),
  error: shallowRef(''), hasAgentSpoken: shallowRef(false), elapsedS: shallowRef(0),
  agentBands: shallowRef([]), userBands: shallowRef([]), captions: shallowRef([]),
  agentSpeaking: shallowRef(false), userSpeaking: shallowRef(false), micEnabled: shallowRef(false),
  micPending: shallowRef(false), liveHint: shallowRef(), endedByTimer: shallowRef(false),
  volume: shallowRef(100), connect: vi.fn(), unlockAudio: vi.fn(), end: vi.fn(), request: vi.fn(), setMic: vi.fn(),
})
let live = state()
vi.mock('@/composables/live-session', () => ({ useLiveSession: () => live }))
vi.mock('quasar', () => ({ useInterval: () => ({ registerInterval: vi.fn(), removeInterval: vi.fn() }), useQuasar: () => ({ screen: { lt: { sm: false } } }) }))
afterEach(() => { vi.restoreAllMocks() })
async function page(ios = false) {
  const platform: Platform = new BrowserPlatform()
  Object.defineProperties(platform, { kind: { value: 'telegram' }, isIOS: { value: ios } })
  vi.spyOn(api, 'GET').mockResolvedValue({ response: new Response(null, { status: 503 }) })
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/', component: { template: '<div />' } }] })
  await router.push('/')
  const wrapper = mount(SessionPage, { props: { id: 'id' }, global: {
    plugins: [createPinia(), router, i18n], provide: { [PLATFORM_KEY as symbol]: platform, [sessionBackKey as symbol]: shallowRef() },
    mocks: { $q: { screen: { lt: { sm: false } } } },
    stubs: { BrowserHandoff: { props: ['message'], template: '<div data-handoff>{{ message }}</div>' },
      SpeechActivity: true, InterviewHintPanel: true, QBtn: { props: ['label'], template: '<button>{{ label }}</button>' },
      QLayout: { template: '<div><slot /></div>' }, QPageContainer: { template: '<section data-container><slot /></section>' },
      QPage: { template: '<div><slot /></div>' }, QIcon: true, QSpinner: true,
    },
  } })
  await flushPromises()
  return wrapper
}
it('shows browser handoff before starting on iOS', async () => {
  live = state()
  const wrapper = await page(true)
  expect(wrapper.get('[data-handoff]').text()).toBe(i18n.global.t('handoff.ios'))
  expect(live.connect).not.toHaveBeenCalled()
  wrapper.unmount()
})
it.each(['audio', 'device'])('keeps recovery controls usable before greeting on %s failure', async (failure) => {
  live = state()
  live.phase.value = 'live'
  const wrapper = await page()
  expect(wrapper.get('[data-container]').attributes('inert')).toBeDefined()
  if (failure === 'audio') live.needsAudioUnlock.value = true
  else live.fallback.value = 'device-error'
  await flushPromises()
  expect(wrapper.get('[data-container]').attributes('inert')).toBeUndefined()
  expect(wrapper.text()).toContain(i18n.global.t(failure === 'audio' ? 'handoff.unlock' : 'handoff.voiceUnavailable'))
  wrapper.unmount()
})

it('explains the preflight failure reason', async () => {
  live = state()
  live.fallback.value = 'mic-denied'
  const wrapper = await page()
  expect(wrapper.get('[data-handoff]').text()).toBe(i18n.global.t('handoff.reason.mic-denied'))
  wrapper.unmount()
})
