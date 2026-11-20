<script setup lang="ts">
import { LocalStorage } from 'quasar'
import { computed, shallowRef } from 'vue'
import { useI18n } from 'vue-i18n'

import SettingsSelect from '@/components/SettingsSelect.vue'
import { readVoice, VOICE_KEY } from '@/features/settings/preferences'
import type { AppLocale } from '@/i18n'

const { locale, t } = useI18n({ useScope: 'global' })
const savedVoice = readVoice()
const gender = shallowRef<'female' | 'male'>(savedVoice?.endsWith('_male') ? 'male' : 'female')
const accent = shallowRef<'american' | 'british'>(
  savedVoice?.startsWith('british_') ? 'british' : 'american',
)

const languages: { label: string; value: AppLocale }[] = [
  { label: 'English', value: 'en-US' },
  { label: 'Русский', value: 'ru-RU' },
]
const voices = computed<{ label: string; value: 'female' | 'male' }[]>(() => [
  { label: t('settings.female'), value: 'female' },
  { label: t('settings.male'), value: 'male' },
])
const accents = computed<{ label: string; value: 'american' | 'british' }[]>(() => [
  { label: t('settings.american'), value: 'american' },
  { label: t('settings.british'), value: 'british' },
])

function saveVoice(): void {
  LocalStorage.set(VOICE_KEY, `${accent.value}_${gender.value}`)
}
</script>

<template>
  <q-page class="app-page">
    <div class="settings-fields">
      <q-card flat bordered>
        <q-card-section>
          <SettingsSelect
            v-model="locale"
            :options="languages" :label="t('settings.interfaceLanguage')"
          />
        </q-card-section>
      </q-card>

      <q-card flat bordered>
        <q-card-section class="column q-gutter-md">
          <h2 class="text-h6 q-my-none">{{ t('settings.interviewerVoice') }}</h2>
          <SettingsSelect
            v-model="gender"
            :options="voices" :label="t('settings.voice')" @update:model-value="saveVoice"
          />
          <SettingsSelect
            v-model="accent"
            :options="accents" :label="t('settings.accent')" @update:model-value="saveVoice"
          />
          <p class="text-caption text-grey-7 q-mb-none">{{ t('settings.voiceHint') }}</p>
        </q-card-section>
      </q-card>
    </div>
  </q-page>
</template>

<style scoped>
.settings-fields {
  display: grid;
  gap: 16px;
  max-width: 560px;
}
</style>
