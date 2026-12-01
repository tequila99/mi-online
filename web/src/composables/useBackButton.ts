import { type InjectionKey, onScopeDispose, type ShallowRef, watch } from 'vue'
import { useRouter } from 'vue-router'

import { usePlatform } from './platform'

export const sessionBackKey: InjectionKey<ShallowRef<(() => boolean) | undefined>> = Symbol('sessionBack')

export function useBackButton(onSessionBack: () => boolean): void {
  const platform = usePlatform()
  const router = useRouter()
  if (!platform.backButton.available) return

  function onBack(): void {
    const route = router.currentRoute.value
    platform.haptics.impact('light')
    if (route.name === 'session' && onSessionBack()) return
    if (router.options.history.state.back) router.back()
    else void router.replace({ name: route.meta.parent ?? 'interviews' })
  }

  let hide: (() => void) | undefined
  watch(() => router.currentRoute.value, (route) => {
    const needed = !!route.name && route.name !== 'interviews' && !route.meta.public
    if (needed && !hide) hide = platform.backButton.show(onBack)
    else if (!needed && hide) {
      hide()
      hide = undefined
    }
  }, { immediate: true })
  onScopeDispose(() => hide?.())
}
