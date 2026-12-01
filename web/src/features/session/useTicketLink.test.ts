import { mount, flushPromises } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import { defineComponent, type MaybeRefOrGetter } from 'vue'
import { api } from '@/api/client'
import { PLATFORM_KEY } from '@/composables/platform'
import { BrowserPlatform } from '@/platform'
import { useTicketLink } from './useTicketLink'

afterEach(() => { vi.restoreAllMocks(); vi.useRealTimers() })
function mountLink(destination: MaybeRefOrGetter<string>, platform = new BrowserPlatform()) {
  let link!: ReturnType<typeof useTicketLink>
  const wrapper = mount(defineComponent({ setup() { link = useTicketLink(destination); return () => null } }), {
    global: { provide: { [PLATFORM_KEY as symbol]: platform } },
  })
  return { link, wrapper }
}

it('preissues, opens synchronously, renews and stops on unmount', async () => {
  vi.useFakeTimers()
  const post = vi.spyOn(api, 'POST').mockResolvedValue({ data: { url: 'https://example.test/#/ticket?t=secret', expires_in: 60 }, response: new Response() } as never)
  const platform = new BrowserPlatform()
  const open = vi.spyOn(platform, 'openExternal').mockImplementation(() => {})
  const { link, wrapper } = mountLink('/cv', platform)
  await flushPromises()
  expect(post).toHaveBeenCalledOnce()
  expect(link.ready.value).toBe(true)
  link.open()
  expect(open).toHaveBeenCalledWith('https://example.test/#/ticket?t=secret')
  // A used link is dropped at once: a second tap waits for a fresh one.
  expect(link.ready.value).toBe(false)
  link.open()
  expect(open).toHaveBeenCalledOnce()
  await flushPromises()
  expect(post).toHaveBeenCalledTimes(2)
  expect(link.ready.value).toBe(true)
  await vi.advanceTimersByTimeAsync(45000)
  expect(post).toHaveBeenCalledTimes(3)
  wrapper.unmount()
  await vi.advanceTimersByTimeAsync(45000)
  expect(post).toHaveBeenCalledTimes(3)
})

it('immediately issues for a changed destination after an in-flight response', async () => {
  const { shallowRef } = await import('vue')
  const destination = shallowRef('/cv')
  let resolve!: (value: unknown) => void
  const post = vi.spyOn(api, 'POST').mockImplementationOnce(() => new Promise((done) => { resolve = done }) as never)
    .mockResolvedValue({ data: { url: 'https://example.test/#/ticket?t=new', expires_in: 60 }, response: new Response() } as never)
  const { link, wrapper } = mountLink(destination)
  destination.value = '/'
  await flushPromises()
  resolve({ data: { url: 'old', expires_in: 60 }, response: new Response() })
  await flushPromises()
  expect(post).toHaveBeenCalledTimes(2)
  expect(post.mock.calls[1]?.[1]).toEqual({ body: { return_to: '/' } })
  expect(link.ready.value).toBe(true)
  wrapper.unmount()
})
