import { type InjectionKey, type ShallowRef, watchEffect } from 'vue'
import { useRouter } from 'vue-router'

import { usePlatform } from './platform'

export const sessionBackKey: InjectionKey<ShallowRef<(() => boolean) | undefined>> = Symbol('sessionBack')

export function useBackButton(onSessionBack: () => boolean): void {
  const platform = usePlatform()
  const router = useRouter()
  if (!platform.backButton.available) return

  watchEffect((onCleanup) => {
    const route = router.currentRoute.value
    if (!route.name || route.name === 'interviews' || route.meta.public) return
    onCleanup(platform.backButton.show(() => {
      platform.haptics.impact('light')
      if (route.name === 'session' && onSessionBack()) return
      if (router.options.history.state.back) router.back()
      else void router.replace({ name: route.meta.parent ?? 'interviews' })
    }))
  })
}
