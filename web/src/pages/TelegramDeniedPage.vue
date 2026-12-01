<script setup lang="ts">
import { useI18n } from 'vue-i18n'
import { telegramFailure } from '@/api/telegram-session'
import { telegramLaunchFailed } from '@/platform'
const { t } = useI18n()
</script>

<template>
  <main class="q-pa-lg" role="alert">
    <h1>{{ t('telegram.title') }}</h1>
    <p>{{ t(`telegram.${telegramLaunchFailed ? 'open' : telegramFailure}`) }}</p>
  </main>
</template>
