<script setup lang="ts">
import { LocalStorage, useQuasar } from 'quasar'

const quasar = useQuasar()
const dark = LocalStorage.getItem<boolean>('mockint.dark')
if (dark !== null) quasar.dark.set(dark)
</script>

<template>
  <router-view />
</template>
