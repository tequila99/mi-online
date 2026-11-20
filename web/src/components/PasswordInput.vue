<script setup lang="ts">
import { mdiEyeOutline, mdiEyeOffOutline } from '@mdi/js'
import { shallowRef } from 'vue'
import { useI18n } from 'vue-i18n'

const password = defineModel<string>({ required: true })
const visible = shallowRef(false)
const { t } = useI18n()
</script>

<template>
  <q-input v-model="password" outlined :type="visible ? 'text' : 'password'" maxlength="128" required>
    <template #append>
      <q-btn
        flat round dense type="button"
        :icon="visible ? mdiEyeOffOutline : mdiEyeOutline"
        :aria-label="visible ? t('auth.hidePassword') : t('auth.showPassword')"
        @click="visible = !visible"
      />
    </template>
  </q-input>
</template>
