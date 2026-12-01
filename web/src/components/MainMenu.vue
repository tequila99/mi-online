<script setup lang="ts">
import {
  mdiAccountVoice, mdiClose, mdiDeleteOutline, mdiFileDocumentOutline, mdiLogout, mdiPlus, mdiThemeLightDark, mdiCogOutline,
} from '@mdi/js'
import { LocalStorage, useQuasar } from 'quasar'
import { onMounted, shallowRef } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'

import { api, type CVUploaded, type Schemas } from '@/api/client'
import CvUploadDialog from '@/components/CvUploadDialog.vue'
import { useNotify } from '@/composables/useHaptics'
import { useResumeDeletion } from '@/features/cv/useResumeDeletion'
import { platform } from '@/platform'
import { useAuthStore } from '@/stores/auth'

const { t } = useI18n()

const emit = defineEmits<{ close: [] }>()
const auth = useAuthStore()
const router = useRouter()
const route = useRoute()
const quasar = useQuasar()
const notify = useNotify()
const resumes = shallowRef<Schemas['CVSummary'][]>([])
const loading = shallowRef(true)
const failed = shallowRef(false)
const uploadOpen = shallowRef(false)

const { deleting, confirmDelete } = useResumeDeletion((id) => {
  resumes.value = resumes.value.filter((cv) => cv.cv_id !== id)
  if (route.name === 'cv' && route.params.id === id) {
    emit('close')
    void router.replace({ name: 'resumes' })
  }
})

async function loadResumes(): Promise<void> {
  loading.value = true
  failed.value = false
  try {
    const { data } = await api.GET('/api/cv')
    if (data) resumes.value = data
    else failed.value = true
  } catch {
    failed.value = true
  } finally {
    loading.value = false
  }
}

onMounted(loadResumes)

async function openUploaded(cv: CVUploaded): Promise<void> {
  emit('close')
  await router.push({ name: 'cv', params: { id: cv.cv_id } })
}

function setDark(enabled: boolean): void {
  quasar.dark.set(enabled)
  LocalStorage.set('mockint.dark', enabled)
}

async function logout(): Promise<void> {
  try {
    await auth.logout()
    emit('close')
    await router.replace({ name: 'login' })
  } catch {
    notify({ type: 'negative', message: t('common.logoutFailed') })
  }
}
</script>

<template>
  <aside id="main-menu" class="main-menu" :aria-label="t('common.mainMenu')">
    <div class="menu-heading">
      <h2>{{ t('common.menu') }}</h2>
      <q-btn flat round dense :icon="mdiClose" :aria-label="t('common.closeMenu')" @click="emit('close')" />
    </div>

    <nav class="menu-nav" :aria-label="t('common.sections')">
      <q-list>
        <q-item clickable :to="{ name: 'interviews' }" exact active-class="menu-active" @click="emit('close')">
          <q-item-section avatar><q-icon :name="mdiAccountVoice" /></q-item-section>
          <q-item-section>{{ t('navigation.interviews') }}</q-item-section>
        </q-item>
      </q-list>
    </nav>

    <div class="menu-bottom">
      <section aria-labelledby="menu-cv">
        <div class="resume-heading">
          <q-item
            clickable
            :to="{ name: 'resumes' }"
            active-class="menu-active"
            @click="emit('close')"
          >
            <q-item-section><h3 id="menu-cv">{{ t('navigation.resumes') }}</h3></q-item-section>
          </q-item>
          <q-btn flat round dense :icon="mdiPlus" :aria-label="t('resumes.add')" @click="uploadOpen = true">
            <q-tooltip>{{ t('resumes.add') }}</q-tooltip>
          </q-btn>
        </div>
        <q-spinner v-if="loading" class="q-ma-sm" :aria-label="t('resumes.loading')" />
        <q-btn v-else-if="failed" flat no-caps dense :label="t('resumes.retry')" @click="loadResumes" />
        <p v-else-if="!resumes.length" class="menu-empty">{{ t('resumes.shortcutEmpty') }}</p>
        <q-list v-else class="resume-list" aria-labelledby="menu-cv">
          <div v-for="cv in resumes" :key="cv.cv_id" class="resume-shortcut">
            <q-item
              clickable
              :to="{ name: 'cv', params: { id: cv.cv_id } }"
              :active="route.name === 'cv' && route.params.id === cv.cv_id"
              active-class="menu-active"
              :title="cv.title"
              @click="emit('close')"
            >
              <q-item-section avatar><q-icon :name="mdiFileDocumentOutline" size="18px" /></q-item-section>
              <q-item-section><q-item-label lines="1">{{ cv.title }}</q-item-label></q-item-section>
            </q-item>
            <q-btn
              flat round dense size="sm" :icon="mdiDeleteOutline" class="resume-delete"
              :aria-label="t('resumes.deleteNamed', { name: cv.title })"
              :disable="deleting !== null" @click="confirmDelete(cv)"
            >
              <q-tooltip>{{ t('resumes.deleteOne') }}</q-tooltip>
            </q-btn>
          </div>
        </q-list>
      </section>

      <q-separator class="q-my-sm" />

      <q-item clickable :to="{ name: 'settings' }" active-class="menu-active" @click="emit('close')">
        <q-item-section avatar><q-icon :name="mdiCogOutline" /></q-item-section>
        <q-item-section>{{ t('navigation.settings') }}</q-item-section>
      </q-item>
      <q-item tag="label">
        <q-item-section avatar><q-icon :name="mdiThemeLightDark" /></q-item-section>
        <q-item-section>{{ t('common.darkMode') }}</q-item-section>
        <q-item-section side>
          <q-toggle :model-value="quasar.dark.isActive" :aria-label="t('common.darkMode')" @update:model-value="setDark" />
        </q-item-section>
      </q-item>
      <q-item v-if="platform.canLogout" clickable @click="logout">
        <q-item-section avatar><q-icon :name="mdiLogout" /></q-item-section>
        <q-item-section>{{ t('common.logout') }}</q-item-section>
      </q-item>
    </div>
    <CvUploadDialog v-model="uploadOpen" @uploaded="openUploaded" />
  </aside>
</template>

<style scoped>
.main-menu {
  height: 100%;
  display: flex;
  flex-direction: column;
  padding: 12px;
  background: var(--app-surface);
  overflow: auto;
}
.menu-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 4px 8px 12px;
}
.menu-heading h2, .menu-bottom h3 {
  margin: 0;
  font-size: 16px;
  line-height: 1.5;
}
.menu-nav {
  min-height: 0;
  overflow: auto;
}
.menu-bottom {
  flex-shrink: 0;
  margin-top: auto;
  padding-top: 12px;
  padding-bottom: env(safe-area-inset-bottom);
}
.menu-empty {
  margin: 0;
  padding: 4px 12px;
  color: var(--app-muted);
  font-size: 13px;
}
.main-menu .q-item {
  border-radius: 10px;
  padding-inline: 12px;
}
.main-menu .q-item__section--avatar {
  min-width: 36px;
  padding-right: 12px;
}
.menu-active {
  background: var(--app-tint);
  color: var(--app-accent-text);
  font-weight: 600;
}
.resume-list {
  max-height: min(9rem, 27dvh);
  overflow: auto;
  overscroll-behavior: contain;
}
.resume-heading,
.resume-shortcut {
  display: flex;
  align-items: center;
  gap: 4px;
}
.resume-heading .q-item,
.resume-list .q-item {
  flex: 1;
  min-width: 0;
  min-height: 36px;
  padding-block: 4px;
}
</style>
