/* eslint-disable vue/one-component-per-file -- small composable hosts, local to this test */
import { flushPromises, mount } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import { defineComponent, h, nextTick, shallowRef } from 'vue'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'

import { PLATFORM_KEY } from './platform'
import { useBackButton } from './useBackButton'
import { usePrimaryAction } from './usePrimaryAction'
import { BrowserPlatform, type Platform, type PrimaryAction } from '@/platform'

function fakePlatform() {
  let back: (() => void) | undefined
  const set = vi.fn<(action: PrimaryAction | null) => void>()
  const impact = vi.fn()
  const show = vi.fn()
  const hide = vi.fn()
  const platform: Platform = Object.assign(new BrowserPlatform(), {
    kind: 'telegram' as const,
    backButton: { available: true, show: (handler: () => void) => {
      show()
      back = handler
      return () => { hide(); back = undefined }
    } },
    primaryAction: { available: true, set },
    haptics: { impact, notify: vi.fn() },
  })
  return { platform, set, impact, show, hide, back: () => back }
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

it('keeps Back shown across nested screens', async () => {
  const screen = { template: '<div />' }
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/', name: 'interviews', component: screen },
    { path: '/cv', name: 'resumes', component: screen },
    { path: '/cv/:id', name: 'cv', meta: { parent: 'resumes' }, component: screen },
  ] })
  const fake = fakePlatform()
  await router.push('/')
  const wrapper = mount(defineComponent({ setup: () => { useBackButton(() => false); return () => null } }), {
    global: { plugins: [router], provide: { [PLATFORM_KEY]: fake.platform } },
  })
  await router.push('/cv')
  await router.push('/cv/42')
  expect(fake.show).toHaveBeenCalledTimes(1)
  expect(fake.hide).not.toHaveBeenCalled()
  fake.back()?.()
  await flushPromises()
  expect(router.currentRoute.value.name).toBe('resumes')
  await router.push('/')
  expect(fake.hide).toHaveBeenCalledTimes(1)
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
  await flushPromises()
  expect(current()).toBeNull()
  wrapper.unmount()
})

it('hands the main button to the next page without hiding it in between', async () => {
  const fake = fakePlatform()
  const page = (label: string) => defineComponent({
    setup() {
      usePrimaryAction(() => ({ label, enabled: true, onClick: () => {} }))
      return () => null
    },
  })
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/', name: 'interviews', component: () => Promise.resolve(page('interview')) },
    { path: '/cv', name: 'resumes', component: () => Promise.resolve(page('resume')) },
  ] })
  await router.push('/')
  const wrapper = mount(defineComponent({ setup: () => () => h(RouterView) }), {
    global: { plugins: [router], provide: { [PLATFORM_KEY]: fake.platform } },
  })
  await flushPromises()
  const labels = () => fake.set.mock.calls.map(([action]) => action?.label ?? null)
  expect(labels()).toEqual(['interview'])

  await router.push('/cv')
  await flushPromises()
  await router.push('/')
  await flushPromises()
  expect(labels()).toEqual(['interview', 'resume', 'interview'])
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
