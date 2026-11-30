/* eslint-disable vue/one-component-per-file -- small composable hosts, local to this test */
import { flushPromises, mount } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import { defineComponent, h, nextTick, shallowRef } from 'vue'
import { createMemoryHistory, createRouter } from 'vue-router'

import { PLATFORM_KEY } from './platform'
import { useBackButton } from './useBackButton'
import { usePrimaryAction } from './usePrimaryAction'
import { BrowserPlatform, type Platform, type PrimaryAction } from '@/platform'

function fakePlatform() {
  let back: (() => void) | undefined
  const set = vi.fn<(action: PrimaryAction | null) => void>()
  const impact = vi.fn()
  const platform: Platform = Object.assign(new BrowserPlatform(), {
    kind: 'telegram' as const,
    backButton: { available: true, show: (handler: () => void) => {
      back = handler
      return () => { back = undefined }
    } },
    primaryAction: { available: true, set },
    haptics: { impact, notify: vi.fn() },
  })
  return { platform, set, impact, back: () => back }
}

it('hides Back on the root and public screens and walks the history elsewhere', async () => {
  const screen = { template: '<div />' }
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/', name: 'interviews', component: screen },
    { path: '/login', name: 'login', meta: { public: true }, component: screen },
    { path: '/cv', name: 'resumes', component: screen },
    { path: '/cv/:id', name: 'cv', meta: { parent: 'resumes' }, component: screen },
  ] })
  const fake = fakePlatform()
  await router.push('/')
  const wrapper = mount(defineComponent({ setup: () => { useBackButton(() => false); return () => null } }), {
    global: { plugins: [router], provide: { [PLATFORM_KEY]: fake.platform } },
  })
  expect(fake.back()).toBeUndefined()
  await router.push('/login')
  expect(fake.back()).toBeUndefined()

  await router.push('/')
  await router.push('/cv')
  await router.push('/cv/42')
  fake.back()?.()
  await flushPromises()
  expect(fake.impact).toHaveBeenCalledWith('light')
  expect(router.currentRoute.value.name).toBe('resumes')
  fake.back()?.()
  await flushPromises()
  expect(router.currentRoute.value.name).toBe('interviews')
  expect(fake.back()).toBeUndefined()
  wrapper.unmount()
})

it('returns the main button to the previous owner whichever owner leaves first', async () => {
  const fake = fakePlatform()
  const owner = (label: string, enabled = shallowRef(true)) => defineComponent({
    setup() {
      const { inline } = usePrimaryAction(() => ({ label, enabled: enabled.value, onClick: vi.fn() }))
      return () => h('span', String(inline))
    },
  })
  const listEnabled = shallowRef(true)
  const showList = shallowRef(true)
  const showDialog = shallowRef(false)
  const List = owner('list', listEnabled)
  const Dialog = owner('dialog')
  const wrapper = mount(defineComponent({
    setup: () => () => [showList.value ? h(List) : null, showDialog.value ? h(Dialog) : null],
  }), { global: { provide: { [PLATFORM_KEY]: fake.platform } } })
  const current = () => fake.set.mock.lastCall?.[0]

  expect(wrapper.text()).toBe('false')
  expect(current()?.label).toBe('list')
  showDialog.value = true
  await nextTick()
  expect(current()?.label).toBe('dialog')

  // A covered owner may change, but it must not take the button back.
  listEnabled.value = false
  await nextTick()
  expect(current()).toMatchObject({ label: 'dialog', enabled: true })

  current()?.onClick()
  expect(fake.impact).toHaveBeenCalledWith('light')

  showList.value = false
  await nextTick()
  expect(current()?.label).toBe('dialog')
  showDialog.value = false
  await nextTick()
  expect(current()).toBeNull()
  wrapper.unmount()
})

it('keeps inline actions in the browser', () => {
  const wrapper = mount(defineComponent({
    setup() {
      const { inline } = usePrimaryAction(() => ({ label: 'x', enabled: true, onClick: () => {} }))
      return () => h('span', String(inline))
    },
  }))
  expect(wrapper.text()).toBe('true')
})
