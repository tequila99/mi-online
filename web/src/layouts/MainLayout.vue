<script setup lang="ts">
import { mdiAccountVoice, mdiChartBox, mdiKeyOutline } from '@mdi/js'
import { ref } from 'vue'

import ApiKeyDialog from '@/components/ApiKeyDialog.vue'
import { useAuthStore } from '@/stores/auth'

const auth = useAuthStore()
const keyDialog = ref(false)
</script>

<template>
  <q-layout view="hHh lpR fFf">
    <q-header elevated>
      <q-toolbar>
        <q-toolbar-title>Mock Interviews</q-toolbar-title>
        <q-btn
          flat
          round
          :icon="mdiKeyOutline"
          :color="auth.rejected || !auth.hasKey ? 'warning' : undefined"
          aria-label="Ключ доступа"
          @click="keyDialog = true"
        >
          <q-tooltip>Ключ доступа к API</q-tooltip>
        </q-btn>
      </q-toolbar>
    </q-header>

    <q-page-container>
      <q-banner v-if="auth.rejected" class="bg-warning text-dark" dense>
        Сервер не принял ключ доступа.
        <template #action>
          <q-btn flat label="Ввести ключ" @click="keyDialog = true" />
        </template>
      </q-banner>
      <router-view />
    </q-page-container>

    <q-footer elevated>
      <q-tabs align="justify" indicator-color="white" no-caps>
        <q-route-tab :to="{ name: 'setup' }" exact :icon="mdiAccountVoice" label="Интервью" />
        <q-route-tab :to="{ name: 'reports' }" :icon="mdiChartBox" label="Отчёты" />
      </q-tabs>
    </q-footer>

    <ApiKeyDialog v-model="keyDialog" />
  </q-layout>
</template>
