import { afterEach, expect, it, vi } from 'vitest'
import { preflight } from './mediaPreflight'

afterEach(() => { vi.unstubAllGlobals(); vi.useRealTimers() })
function context(state = 'running') {
  return { state, sampleRate: 48000, resume: vi.fn().mockResolvedValue(undefined),
    createBuffer: vi.fn(), destination: {},
    createBufferSource: () => ({ connect: vi.fn(), disconnect: vi.fn(), start: vi.fn(), buffer: null, onended: null }),
  } as unknown as AudioContext
}
it('unlocks in the gesture and stops the preflight capture', async () => {
  const stop = vi.fn()
  const ctx = context()
  const capture = vi.fn().mockResolvedValue({ getTracks: () => [{ stop }] })
  vi.stubGlobal('navigator', { mediaDevices: { getUserMedia: capture } })
  const result = preflight(ctx)
  expect(ctx.resume).toHaveBeenCalledOnce()
  expect(capture).toHaveBeenCalledWith({ audio: true })
  expect(await result).toBe('ok')
  expect(stop).toHaveBeenCalledOnce()
})
it('distinguishes microphone denial and blocked playback', async () => {
  vi.stubGlobal('navigator', { mediaDevices: { getUserMedia: vi.fn().mockRejectedValue(new DOMException('Denied', 'NotAllowedError')) } })
  expect(await preflight(context())).toBe('mic-denied')
  vi.stubGlobal('navigator', { mediaDevices: { getUserMedia: vi.fn().mockResolvedValue({ getTracks: () => [] }) } })
  expect(await preflight(context('suspended'))).toBe('playback-blocked')
})
it('times out and stops a capture that arrives late', async () => {
  vi.useFakeTimers()
  const stop = vi.fn()
  let resolve!: (stream: unknown) => void
  vi.stubGlobal('navigator', { mediaDevices: { getUserMedia: () => new Promise((done) => { resolve = done }) } })
  const result = preflight(context())
  await vi.advanceTimersByTimeAsync(15000)
  expect(await result).toBe('timeout')
  resolve({ getTracks: () => [{ stop }] })
  await Promise.resolve()
  expect(stop).toHaveBeenCalledOnce()
})
