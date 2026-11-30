import { mount, flushPromises } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { afterEach, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import { i18n } from '@/i18n'
import TicketPage from './TicketPage.vue'

const restore = vi.fn().mockResolvedValue(true)
const signedIn = vi.fn().mockResolvedValue(undefined)
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ restore, signedIn }) }))
afterEach(() => { vi.unstubAllGlobals(); vi.clearAllMocks() })
async function page(status = 200, displayName: string | null = '@alice') {
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/ticket', component: TicketPage }, { path: '/cv', component: { template: '<div />' } },
  ] })
  await router.push('/ticket?t=secret')
  const fetchMock = vi.fn().mockImplementation((url: string) => {
    expect(router.currentRoute.value.query.t).toBeUndefined()
    return Promise.resolve(new Response(JSON.stringify(url.endsWith('peek') ? { display_name: displayName } : { return_to: '/cv' }), { status }))
  })
  vi.stubGlobal('fetch', fetchMock)
  const wrapper = mount(TicketPage, { global: { plugins: [router, i18n, createPinia()], stubs: {
    QBtn: { props: ['label'], emits: ['click'], template: '<button @click="$emit(\'click\')">{{ label }}</button>' }, QSpinner: true,
  } } })
  await flushPromises()
  return { wrapper, router, fetchMock }
}
it('removes the token before peek and redeems only after confirmation', async () => {
  const { wrapper, router, fetchMock } = await page()
  expect(wrapper.text()).toContain('@alice')
  expect(wrapper.text()).toContain(i18n.global.t('handoff.replacing'))
  expect(fetchMock).toHaveBeenCalledTimes(1)
  await wrapper.find('button').trigger('click')
  await flushPromises()
  expect(signedIn).toHaveBeenCalledOnce()
  expect(router.currentRoute.value.path).toBe('/cv')
  wrapper.unmount()
})
it('shows the expired link message on 400', async () => {
  const { wrapper } = await page(400)
  expect(wrapper.text()).toContain(i18n.global.t('handoff.expired'))
  expect(wrapper.find('button').exists()).toBe(false)
  wrapper.unmount()
})

it('waits for the existing session before allowing confirmation', async () => {
  let finish!: (value: boolean) => void
  restore.mockImplementationOnce(() => new Promise<boolean>((resolve) => { finish = resolve }))
  const { wrapper, fetchMock } = await page()
  expect(wrapper.find('button').exists()).toBe(false)
  expect(fetchMock).toHaveBeenCalledTimes(1)
  finish(true)
  await flushPromises()
  expect(wrapper.text()).toContain(i18n.global.t('handoff.replacing'))
  expect(wrapper.find('button').exists()).toBe(true)
  wrapper.unmount()
})

it('localizes the placeholder for an account without a Telegram name', async () => {
  const { wrapper } = await page(200, null)
  expect(wrapper.text()).toContain(i18n.global.t('handoff.confirm', { name: i18n.global.t('handoff.telegramAccount') }))
  wrapper.unmount()
})
