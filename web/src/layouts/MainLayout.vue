<script setup lang="ts">
import { mdiAccountVoice, mdiFileDocumentOutline, mdiMenu } from '@mdi/js'
import { onMounted, onUnmounted, provide, shallowRef } from 'vue'
import { useRoute } from 'vue-router'
import { useI18n } from 'vue-i18n'

import { usePlatform } from '@/composables/platform'
import { useProfileStore } from '@/stores/profile'
import MainMenu from '@/components/MainMenu.vue'
import { removedResumeKey } from '@/features/cv/useResumeDeletion'

const { t } = useI18n()
const profile = useProfileStore()
const telegram = usePlatform().kind === 'telegram'

const route = useRoute()
provide(removedResumeKey, shallowRef<string | null>(null))
const menuOpen = shallowRef(false)
const portrait = window.matchMedia('(max-width: 767px) and (orientation: portrait)')
const showFooter = shallowRef(portrait.matches)

function updateFooter(event: MediaQueryListEvent): void {
  showFooter.value = event.matches
}

onMounted(() => portrait.addEventListener('change', updateFooter))
onUnmounted(() => portrait.removeEventListener('change', updateFooter))
</script>

<template>
  <q-layout view="hHh LpR fFf" :class="{ 'telegram-layout': telegram }">
    <q-header class="app-header">
      <q-toolbar class="app-toolbar">
        <q-btn
          flat
          round
          :icon="mdiMenu"
          :aria-label="t('common.mainMenu')"
          aria-controls="main-menu"
          :aria-expanded="menuOpen"
          @click="menuOpen = !menuOpen"
        />
        <q-toolbar-title>
          <h1 v-if="route.meta.title" class="app-section-title q-my-none">{{ t(route.meta.title) }}</h1>
        </q-toolbar-title>
      </q-toolbar>
    </q-header>

    <q-drawer v-model="menuOpen" side="left" overlay bordered behavior="mobile" :width="288" no-swipe-open>
      <MainMenu v-if="menuOpen" @close="menuOpen = false" />
    </q-drawer>

    <q-page-container>
      <q-banner v-if="profile.failed" role="alert">
        {{ t('quota.loadFailed') }}
        <template #action><q-btn flat :label="t('common.retry')" @click="profile.refresh" /></template>
      </q-banner>
      <router-view />
    </q-page-container>

    <q-footer v-if="showFooter" class="app-footer">
      <q-tabs align="justify" active-color="primary" no-caps>
        <q-route-tab :to="{ name: 'interviews' }" exact :icon="mdiAccountVoice" :label="t('navigation.interviews')" />
        <q-route-tab :to="{ name: 'resumes' }" :icon="mdiFileDocumentOutline" :label="t('navigation.resumes')" />
      </q-tabs>
    </q-footer>
  </q-layout>
</template>
