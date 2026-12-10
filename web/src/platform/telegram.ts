import { shallowRef } from 'vue'

import type { Platform, PrimaryAction } from '.'

// Enable only if the Android device check finds the WebView file picker broken.
export const TELEGRAM_FILE_PICKER_BROKEN = false

const REDRAW_DELAY_MS = 400

export function nudgeColor(hex: string): string {
  if (!/^#[\da-f]{6}$/i.test(hex)) return hex
  const blue = parseInt(hex.slice(5), 16)
  return `${hex.slice(0, 5)}${(blue < 255 ? blue + 1 : blue - 1).toString(16).padStart(2, '0')}`.toLowerCase()
}

export async function createTelegramPlatform(): Promise<Platform> {
  const sdk = await import('@tma.js/sdk-vue')
  sdk.init()
  const raw = sdk.retrieveRawInitData()
  if (!raw) throw new Error('Missing Telegram launch data')
  if (import.meta.env.VITE_TELEGRAM_DEBUG === true || new URLSearchParams(location.search).get('debug') === '1') {
    const { default: eruda } = await import('eruda')
    eruda.init()
  }

  const { backButton, mainButton, miniApp, themeParams, viewport, hapticFeedback, closingBehavior, swipeBehavior } = sdk
  for (const feature of [themeParams, miniApp, backButton, mainButton, closingBehavior, swipeBehavior]) {
    if (feature.mount.isAvailable()) feature.mount()
  }
  if (backButton.hide.isAvailable()) backButton.hide()
  if (mainButton.hide.isAvailable()) mainButton.hide()
  if (closingBehavior.disableConfirmation.isAvailable()) closingBehavior.disableConfirmation()
  if (swipeBehavior.enableVertical.isAvailable()) swipeBehavior.enableVertical()

  const colorScheme = shallowRef<'light' | 'dark' | null>(null)
  if (themeParams.isMounted()) {
    colorScheme.value = themeParams.isDark() ? 'dark' : 'light'
    themeParams.isDark.sub((dark) => { colorScheme.value = dark ? 'dark' : 'light' })
  }

  if (viewport.mount.isAvailable()) {
    try {
      await viewport.mount({ timeout: 1000 })
      if (viewport.bindCssVars.isAvailable() && !viewport.isCssVarsBound()) {
        viewport.bindCssVars()
        const stableHeight = '--tg-viewport-stable-height'
        if (viewport.stableHeight() <= 0) document.documentElement.style.removeProperty(stableHeight)
      }
    } catch {
      // Telegram can leave a viewport request unanswered. CSS keeps its fallback values.
    }
  }
  if (viewport.expand.isAvailable()) viewport.expand()

  const launchPlatform = sdk.retrieveLaunchParams().tgWebAppPlatform
  // Telegram Android's BotButtons.verifyDrawable omits the text drawable, so the label
  // animation is not redrawn and the old text stays (#23). A 1/255 color shift makes
  // AnimatedColor invalidate every frame. The legacy BotWebViewMenuContainer is not
  // covered, but it does not have the bug.
  const androidRedraw = launchPlatform === 'android'
  let lastLabel: string | null = null
  let nudged = false
  let redrawTimer: ReturnType<typeof setTimeout> | undefined
  let colorSent = false
  const buttonColor = () => {
    colorSent = true
    // Without a theme color the shift still needs some base, so the default Telegram blue is
    // sent on purpose: skipping it would leave the label unredrawn. Telegram keeps this color.
    const base = themeParams.buttonColor() ?? '#2481cc'
    return (nudged ? nudgeColor(base) : base) as `#${string}`
  }
  // Once we send a color, Telegram keeps it, so follow theme changes ourselves.
  if (androidRedraw && themeParams.isMounted()) {
    themeParams.buttonColor.sub(() => {
      if (colorSent && mainButton.setParams.isAvailable()) mainButton.setParams({ bgColor: buttonColor() })
    })
  }
  // ValueAnimator honors the system animator duration scale and AnimatedColor does not,
  // so at 1.5x or slower this safety redraw may fire before the text animation ends.
  function scheduleRedraw(label: string): void {
    clearTimeout(redrawTimer)
    redrawTimer = setTimeout(() => {
      if (lastLabel !== label || !mainButton.isVisible() || !mainButton.setParams.isAvailable()) return
      nudged = !nudged
      mainButton.setParams({ bgColor: buttonColor() })
    }, REDRAW_DELAY_MS)
  }

  let unsubscribePrimary: (() => void) | undefined
  function applyPrimary(action: PrimaryAction | null): void {
    unsubscribePrimary?.()
    unsubscribePrimary = undefined
    if (!mainButton.setParams.isAvailable() || !mainButton.onClick.isAvailable()) return
    if (!action) {
      clearTimeout(redrawTimer)
      lastLabel = null
      mainButton.setParams({ isVisible: false })
      return
    }
    const params: Parameters<typeof mainButton.setParams>[0] = {
      text: action.label, isVisible: true, isEnabled: action.enabled, isLoaderVisible: action.loading ?? false,
    }
    if (androidRedraw && action.label !== lastLabel) {
      nudged = !nudged
      params.bgColor = buttonColor()
      scheduleRedraw(action.label)
    }
    lastLabel = action.label
    mainButton.setParams(params)
    if (action.enabled) unsubscribePrimary = mainButton.onClick(action.onClick)
  }
  // Send only the last state requested within a tick to keep setup events few.
  let pendingPrimary: { action: PrimaryAction | null } | undefined
  return {
    kind: 'telegram',
    isIOS: launchPlatform === 'ios',
    openExternal(url) { sdk.openLink(url) },
    canLogout: false,
    initData: () => raw,
    async requestWriteAccess() {
      try {
        const user = JSON.parse(new URLSearchParams(raw).get('user') ?? '{}') as { allows_write_to_pm?: boolean }
        if (user.allows_write_to_pm) return true
        if (!sdk.requestWriteAccess.isAvailable()) return false
        return await sdk.requestWriteAccess({ timeout: 15000 }) === 'allowed'
      } catch {
        return false
      }
    },
    ready() {
      if (miniApp.ready.isAvailable()) miniApp.ready()
    },
    backButton: {
      available: backButton.show.isAvailable() && backButton.onClick.isAvailable(),
      show(onClick) {
        if (!backButton.show.isAvailable() || !backButton.onClick.isAvailable()) return () => {}
        const unsubscribe = backButton.onClick(onClick)
        backButton.show()
        return () => {
          unsubscribe()
          if (backButton.hide.isAvailable()) backButton.hide()
        }
      },
    },
    primaryAction: {
      available: mainButton.setParams.isAvailable() && mainButton.onClick.isAvailable(),
      set(action) {
        const scheduled = pendingPrimary !== undefined
        pendingPrimary = { action }
        if (scheduled) return
        queueMicrotask(() => {
          const next = pendingPrimary!.action
          pendingPrimary = undefined
          applyPrimary(next)
        })
      },
    },
    haptics: {
      impact(style) {
        if (hapticFeedback.impactOccurred.isAvailable()) hapticFeedback.impactOccurred(style)
      },
      notify(kind) {
        if (hapticFeedback.notificationOccurred.isAvailable()) hapticFeedback.notificationOccurred(kind)
      },
    },
    colorScheme,
    setChromeColors(header, background) {
      if (miniApp.setHeaderColor.isAvailable() && miniApp.setHeaderColor.supports('rgb')) miniApp.setHeaderColor(header)
      if (miniApp.setBgColor.isAvailable()) miniApp.setBgColor(background)
    },
    onActivated(callback) {
      // Minimizing the mini app does not always fire `visibilitychange` in the WebView.
      return sdk.on('visibility_changed', (payload) => { if (payload.is_visible) callback() })
    },
    guardClosing(on) {
      const confirmation = on ? closingBehavior.enableConfirmation : closingBehavior.disableConfirmation
      const swipe = on ? swipeBehavior.disableVertical : swipeBehavior.enableVertical
      if (confirmation.isAvailable()) confirmation()
      if (swipe.isAvailable()) swipe()
    },
  }
}
