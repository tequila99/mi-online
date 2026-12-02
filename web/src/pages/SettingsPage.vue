<script setup lang="ts">
import { useI18n } from 'vue-i18n'

import AgentsSection from '@/features/agents/AgentsSection.vue'
import SettingsSelect from '@/components/SettingsSelect.vue'
import { useNotify } from '@/composables/useHaptics'
import type { AppLocale } from '@/i18n'
import { useProfileStore } from '@/stores/profile'
import { resetTime } from '@/features/interviews/quota'

const { locale, t } = useI18n({ useScope: 'global' })
const profile = useProfileStore()
const notify = useNotify()
async function changeLanguage(value: string): Promise<void> {
  try { await profile.setLanguage(value === 'ru-RU' ? 'ru-RU' : 'en-US') }
  catch { notify({ type: 'negative', message: t('settings.saveFailed') }) }
}
const languages: { label: string; value: AppLocale }[] = [
  { label: 'English', value: 'en-US' },
  { label: 'Русский', value: 'ru-RU' },
]
</script>

<template>
  <q-page class="app-page">
    <div class="settings-fields">
      <p v-if="profile.quota">
        {{ t('quota.remaining', { count: profile.quota.remaining_today_min }) }}<br>
        {{ t('quota.resets', { time: resetTime(profile.quota.resets_at) }) }}
      </p>
      <q-card flat bordered>
        <q-card-section>
          <SettingsSelect
            :model-value="locale"
            :disabled="profile.savingLanguage || !profile.profile"
            :options="languages"
            :label="t('settings.interfaceLanguage')" @update:model-value="changeLanguage"
          />
        </q-card-section>
      </q-card>
      <AgentsSection v-if="profile.profile?.mcp_enabled" :url="profile.profile.mcp_url ?? ''" />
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
