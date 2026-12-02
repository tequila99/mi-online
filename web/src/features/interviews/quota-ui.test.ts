import { mount } from '@vue/test-utils'
import { createPinia, disposePinia, setActivePinia, type Pinia } from 'pinia'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { defineComponent, nextTick } from 'vue'

import { api } from '@/api/client'
import InterviewSetupDialog from '@/components/InterviewSetupDialog.vue'
import InterviewsPage from '@/pages/InterviewsPage.vue'
import { PLATFORM_KEY } from '@/composables/platform'
import { BrowserPlatform, type Platform, type PrimaryAction } from '@/platform'
import { i18n } from '@/i18n'
import { useProfileStore } from '@/stores/profile'

vi.mock('quasar', async (original) => ({
  ...await original<object>(),
  LocalStorage: { getItem: () => ({ duration_min: 60 }), set: vi.fn() },
  useQuasar: () => ({ notify: vi.fn(), screen: { lt: { sm: false } } }),
}))
vi.mock('vue-router', () => ({ useRoute: () => ({ query: {} }), useRouter: () => ({ push: vi.fn() }) }))
vi.mock('@/features/interviews/useInterviewHistory', async () => {
  const { ref } = await import('vue')
  return { useInterviewHistory: () => ({ search: ref(''), items: ref([]), failed: ref(false), loaded: ref(true), scrollKey: ref(0), load: vi.fn(), retry: vi.fn(), remove: vi.fn() }) }
})
vi.mock('@/features/interviews/useInterviewDeletion', () => ({ useInterviewDeletion: () => ({ deleting: null, confirmDelete: vi.fn() }) }))

const slider = defineComponent({ props: { modelValue: { type: Number, required: true }, max: { type: Number, required: true }, markerLabels: { type: Array, required: true } }, template: '<div />' })
const slot = { template: '<div><slot /></div>' }
const stubs = {
  QDialog: slot, QCard: slot, QCardSection: slot, QCardActions: slot, QPage: slot,
  QSlider: slider, QInput: true, QSelect: true, QBtn: true, QToggle: true,
  QInfiniteScroll: slot, QBanner: slot, ListSearch: true, ListAddButton: true,
}
let pinia: Pinia
beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
  vi.spyOn(api, 'GET').mockResolvedValue({ data: [], response: new Response() })
  useProfileStore().profile = {
    user_id: 'user', unlimited: false, language: null, tier: null,
    mcp_enabled: false, mcp_url: "",
    quota: { used_today_min: 5, remaining_today_min: 5, allowed_max_min: 5, resets_at: '2026-12-01T00:00:00Z' },
  }
})
afterEach(() => { disposePinia(pinia); vi.restoreAllMocks() })

it('clamps a saved long interview to the allowance and uses one marker at five minutes', async () => {
  const wrapper = mount(InterviewSetupDialog, { props: { modelValue: true }, global: { plugins: [pinia, i18n], stubs, mocks: { $q: { screen: { lt: { sm: false } } } } } })
  await nextTick()
  const duration = wrapper.findAllComponents(slider).at(-1)!
  expect(duration.props('max')).toBe(5)
  expect(duration.props('modelValue')).toBe(5)
  expect(duration.props('markerLabels')).toHaveLength(1)
  wrapper.unmount()
})

it('hides the create action with fewer than five minutes and shows when it resets', async () => {
  const store = useProfileStore()
  store.profile = { ...store.profile!, quota: { ...store.quota!, allowed_max_min: 0, remaining_today_min: 3 } }
  const wrapper = mount(InterviewsPage, { global: { plugins: [pinia, i18n], stubs } })
  expect(wrapper.findComponent({ name: 'ListAddButton' }).exists()).toBe(false)
  expect(wrapper.find('[role="status"]').text()).toContain(i18n.global.t('quota.exhausted', { time: new Intl.DateTimeFormat(i18n.global.locale.value, { hour: '2-digit', minute: '2-digit' }).format(new Date(store.quota!.resets_at)) }))
  store.profile = { ...store.profile!, quota: { ...store.quota!, allowed_max_min: 5 } }
  await nextTick()
  expect(wrapper.findComponent({ name: 'ListAddButton' }).exists()).toBe(true)
  wrapper.unmount()
})

it('restores the preferred duration when the profile loads, preserving later user changes', async () => {
  const store = useProfileStore()
  const loaded = store.profile!
  store.profile = null
  const wrapper = mount(InterviewSetupDialog, { props: { modelValue: true }, global: { plugins: [pinia, i18n], stubs, mocks: { $q: { screen: { lt: { sm: false } } } } } })
  const duration = wrapper.findAllComponents(slider).at(-1)!
  expect(duration.props('modelValue')).toBe(5)
  store.profile = { ...loaded, quota: { ...loaded.quota!, allowed_max_min: 30 } }
  await nextTick()
  expect(duration.props('modelValue')).toBe(30)
  duration.vm.$emit('update:modelValue', 10)
  await nextTick()
  store.profile = { ...loaded, quota: { ...loaded.quota!, allowed_max_min: 60 } }
  await nextTick()
  expect(duration.props('modelValue')).toBe(10)
  wrapper.unmount()
})

it('replaces the list action with Start in Telegram and restores it when the dialog closes', async () => {
  const store = useProfileStore()
  const set = vi.fn<(action: PrimaryAction | null) => void>()
  const platform: Platform = Object.assign(new BrowserPlatform(), {
    kind: 'telegram', primaryAction: { available: true, set },
  })
  const wrapper = mount(InterviewsPage, {
    global: {
      plugins: [pinia, i18n], stubs,
      provide: { [PLATFORM_KEY]: platform },
      mocks: { $q: { screen: { lt: { sm: false } } } },
    },
  })
  const current = () => set.mock.lastCall?.[0]
  expect(wrapper.findComponent({ name: 'ListAddButton' }).exists()).toBe(false)
  expect(current()).toMatchObject({ label: i18n.global.t('interviews.newAction'), enabled: true })

  current()?.onClick()
  await nextTick()
  expect(current()).toMatchObject({ label: i18n.global.t('interviews.start'), enabled: true })
  wrapper.getComponent(InterviewSetupDialog).vm.$emit('update:modelValue', false)
  await nextTick()
  expect(current()).toMatchObject({ label: i18n.global.t('interviews.newAction'), enabled: true })

  store.profile = { ...store.profile!, quota: { ...store.quota!, allowed_max_min: 0 } }
  await nextTick()
  expect(current()?.enabled).toBe(false)
  wrapper.unmount()
  await nextTick()
  expect(current()).toBeNull()
})
