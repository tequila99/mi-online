<script setup lang="ts">
import { useI18n } from 'vue-i18n'

import SettingsSelect from '@/components/SettingsSelect.vue'
import type { AppLocale } from '@/i18n'

const { locale, t } = useI18n({ useScope: 'global' })
const languages: { label: string; value: AppLocale }[] = [
  { label: 'English', value: 'en-US' },
  { label: 'Русский', value: 'ru-RU' },
]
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
