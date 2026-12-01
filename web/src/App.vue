<script setup lang="ts">
import { LocalStorage, useQuasar } from 'quasar'
import { provide, shallowRef, watch, watchEffect } from 'vue'

import { usePlatform } from '@/composables/platform'
import { sessionBackKey, useBackButton } from '@/composables/useBackButton'

const quasar = useQuasar()
const platform = usePlatform()
const sessionBack = shallowRef<() => boolean>()
provide(sessionBackKey, sessionBack)
useBackButton(() => sessionBack.value?.() ?? false)

watchEffect(() => {
  const scheme = platform.colorScheme.value
  const dark = LocalStorage.getItem<boolean>('mockint.dark')
  if (dark !== null) quasar.dark.set(dark)
  else if (scheme) quasar.dark.set(scheme === 'dark')
})

if (platform.kind === 'telegram') {
  watch(() => quasar.dark.isActive, () => {
    // Track Quasar's theme, then read the CSS palette after its body class changes.
    const colors = getComputedStyle(document.body)
    const header = colors.getPropertyValue('--app-surface').trim()
    const background = colors.getPropertyValue('--app-bg').trim()
    if (header && background) platform.setChromeColors(header, background)
  }, { flush: 'post', immediate: true })
}
</script>

<template>
  <router-view />
</template>
