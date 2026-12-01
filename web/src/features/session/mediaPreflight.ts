export type PreflightResult = 'ok' | 'mic-denied' | 'mic-unavailable' | 'playback-blocked' | 'timeout'

/** Called directly from a gesture: resume and the silent buffer start before any await. */
export async function preflight(ctx: AudioContext): Promise<PreflightResult> {
  try {
    void ctx.resume().catch(() => undefined)
    const source = ctx.createBufferSource()
    source.buffer = ctx.createBuffer(1, Math.ceil(ctx.sampleRate * 0.05), ctx.sampleRate)
    source.connect(ctx.destination)
    source.onended = () => source.disconnect()
    source.start()
  } catch { return 'playback-blocked' }
  if (!navigator.mediaDevices?.getUserMedia) return 'mic-unavailable'
  let expired = false
  let timer: ReturnType<typeof setTimeout> | undefined
  try {
    const capture = navigator.mediaDevices.getUserMedia({ audio: true }).then((stream) => {
      // Also stop a stream resolved after the timeout; never leave capture running.
      stream.getTracks().forEach((track) => track.stop())
      return 'ok' as const
    })
    const result = await Promise.race([
      capture,
      new Promise<'timeout'>((resolve) => {
        timer = setTimeout(() => { expired = true; resolve('timeout') }, 15000)
      }),
    ])
    if (expired || result === 'timeout') return 'timeout'
    return ctx.state === 'running' ? 'ok' : 'playback-blocked'
  } catch (error) {
    return typeof error === 'object' && error !== null && 'name' in error
      && ['NotAllowedError', 'PermissionDeniedError'].includes(String(error.name))
      ? 'mic-denied' : 'mic-unavailable'
  } finally { clearTimeout(timer) }
}
