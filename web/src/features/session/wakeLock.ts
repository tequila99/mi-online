import { onScopeDispose, watch } from 'vue'

import { usePlatform } from '@/composables/platform'
import wakeMp4 from '@/assets/wake.mp4?url'
import wakeWebm from '@/assets/wake.webm?url'

/**
 * Keep the screen on while `active()` is true. Wake Lock API first; a hidden looping video where
 * the API is missing, rejected, or untrusted (Telegram on iOS). The lock is a nicety, never a
 * condition of the interview, so every failure is swallowed.
 */
export function useScreenWakeLock(active: () => boolean) {
  const platform = usePlatform()
  const videoOnly = platform.kind === 'telegram' && platform.isIOS === true
  let sentinel: WakeLockSentinel | null = null
  let requesting = false
  let video: HTMLVideoElement | null = null

  const visible = (): boolean => document.visibilityState !== 'hidden'

  function ensureVideo(): HTMLVideoElement {
    if (video) return video
    const element = document.createElement('video')
    element.muted = true
    element.loop = true
    element.setAttribute('playsinline', '')
    element.setAttribute('aria-hidden', 'true')
    // Not display:none: a video that is not rendered may be paused by the browser.
    element.style.cssText = 'position:fixed;left:0;top:0;width:1px;height:1px;opacity:0;pointer-events:none'
    for (const [src, type] of [[wakeWebm, 'video/webm'], [wakeMp4, 'video/mp4']] as const) {
      const source = document.createElement('source')
      source.src = src
      source.type = type
      element.appendChild(source)
    }
    document.body.appendChild(element)
    video = element
    return element
  }

  function playVideo(): void {
    try { void ensureVideo().play()?.catch(() => undefined) } catch { /* Optional. */ }
  }

  function stopVideo(): void {
    video?.pause()
    video?.remove()
    video = null
  }

  async function acquire(): Promise<void> {
    if (!active() || !visible()) return
    if (videoOnly || !navigator.wakeLock) return playVideo()
    if ((sentinel && !sentinel.released) || requesting) return
    requesting = true
    try {
      const lock = await navigator.wakeLock.request('screen')
      if (!active()) {
        void lock.release().catch(() => undefined)
        return
      }
      sentinel = lock
      lock.addEventListener('release', () => { if (sentinel === lock) sentinel = null })
    } catch {
      playVideo()
    } finally {
      requesting = false
    }
  }

  function release(): void {
    const lock = sentinel
    sentinel = null
    void lock?.release().catch(() => undefined)
    stopVideo()
  }

  /**
   * Call first in a click handler, before any await: iOS only lets a video start from a gesture.
   * The video plays only when it is the chosen mechanism and is stopped again otherwise.
   */
  function prime(): void {
    if (videoOnly || !navigator.wakeLock) playVideo()
  }

  watch(active, (on) => { if (on) void acquire(); else release() }, { immediate: true })
  const onVisibility = (): void => { if (visible()) void acquire() }
  document.addEventListener('visibilitychange', onVisibility)
  const stopActivated = platform.onActivated(() => void acquire())
  onScopeDispose(() => {
    document.removeEventListener('visibilitychange', onVisibility)
    stopActivated()
    release()
  })

  return { prime, release }
}
