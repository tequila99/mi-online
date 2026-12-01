<script setup lang="ts">
import { mdiDeleteOutline, mdiFileDocumentOutline } from '@mdi/js'
import { computed, inject, onMounted, shallowRef, watch } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'

import BrowserHandoff from '@/components/BrowserHandoff.vue'
import { usePlatform } from '@/composables/platform'
import { TELEGRAM_FILE_PICKER_BROKEN } from '@/platform/telegram'
import ListAddButton from '@/components/ListAddButton.vue'
import ListSearch from '@/components/ListSearch.vue'

import { api, type CVUploaded, type Schemas } from '@/api/client'
import CvUploadDialog from '@/components/CvUploadDialog.vue'
import { usePrimaryAction } from '@/composables/usePrimaryAction'
import { removedResumeKey, useResumeDeletion } from '@/features/cv/useResumeDeletion'

const { t } = useI18n()
const browserUpload = usePlatform().kind === 'telegram' && TELEGRAM_FILE_PICKER_BROKEN

type Resume = Schemas['CVSummary']

const router = useRouter()
const resumes = shallowRef<Resume[]>([])
const search = shallowRef<string | null>('')
const filteredResumes = computed(() => {
  const query = search.value?.trim().toLocaleLowerCase() ?? ''
  return resumes.value.filter((cv) => `${cv.title} ${cv.filename}`.toLocaleLowerCase().includes(query))
})
const loading = shallowRef(true)
const failed = shallowRef(false)
const uploadOpen = shallowRef(false)
const { inline } = usePrimaryAction(() => uploadOpen.value ? null
  : { label: t('resumes.add'), enabled: true, onClick: () => { uploadOpen.value = true } })

const { deleting, confirmDelete } = useResumeDeletion(removeFromList)
const removedResume = inject(removedResumeKey)
if (removedResume) watch(removedResume, (id) => { if (id) removeFromList(id) })

function removeFromList(id: string): void {
  resumes.value = resumes.value.filter((cv) => cv.cv_id !== id)
}

async function load(): Promise<void> {
  loading.value = true
  failed.value = false
  try {
    const { data } = await api.GET('/api/cv')
    if (!data) throw new Error('Could not load resumes')
    resumes.value = data
  } catch {
    failed.value = true
  } finally {
    loading.value = false
  }
}

onMounted(load)

async function openUploaded(cv: CVUploaded): Promise<void> {
  await router.push({ name: 'cv', params: { id: cv.cv_id } })
}

function swipeDelete(cv: Resume, reset: () => void): void {
  reset()
  confirmDelete(cv)
}

</script>

<template>
  <q-page class="app-page resumes-page">
    <BrowserHandoff v-if="browserUpload" return-to="/cv" :message="t('handoff.upload')" />
    <ListSearch
      v-model="search" :placeholder="t('resumes.searchPlaceholder')"
      :label="t('resumes.search')"
    />
    <div v-if="loading" class="flex flex-center q-pa-xl" role="status" :aria-label="t('resumes.loading')">
      <q-spinner color="primary" size="32px" />
    </div>

    <q-banner v-else-if="failed" rounded class="app-list-card" role="alert">
      {{ t('resumes.loadFailed') }}
      <template #action><q-btn flat no-caps :label="t('common.retry')" @click="load" /></template>
    </q-banner>

    <p v-else-if="!resumes.length" class="resume-empty">{{ t('resumes.empty') }}</p>

    <p v-else-if="!filteredResumes.length" class="resume-empty" role="status">{{ t('resumes.noMatches') }}</p>

    <q-list v-else :aria-label="t('resumes.list')">
      <q-slide-item
        v-for="cv in filteredResumes"
        :key="cv.cv_id"
        class="app-list-card q-mb-sm"
        right-color="negative"
        @right="({ reset }) => swipeDelete(cv, reset)"
      >
        <template #right>
          <q-icon :name="mdiDeleteOutline" aria-hidden="true" />
          <span class="q-ml-sm">{{ t('common.delete') }}</span>
        </template>
        <div class="resume-item">
          <q-item clickable :to="{ name: 'cv', params: { id: cv.cv_id } }" class="resume-link" draggable="false">
            <q-item-section avatar>
              <q-avatar :icon="mdiFileDocumentOutline" size="40px" class="app-list-avatar" />
            </q-item-section>
            <q-item-section>
              <q-item-label class="app-list-title" lines="1">{{ cv.title }}</q-item-label>
              <q-item-label v-if="cv.filename !== cv.title" caption lines="1">{{ cv.filename }}</q-item-label>
            </q-item-section>
          </q-item>
          <q-btn
            flat round dense :icon="mdiDeleteOutline" class="resume-delete"
            :aria-label="t('resumes.deleteNamed', { name: cv.title })"
            :disable="deleting !== null"
            @click="confirmDelete(cv)"
          >
            <q-tooltip>{{ t('resumes.deleteOne') }}</q-tooltip>
          </q-btn>
        </div>
      </q-slide-item>
    </q-list>

    <ListAddButton v-if="inline" :label="t('resumes.add')" @click="uploadOpen = true" />
    <CvUploadDialog v-model="uploadOpen" @uploaded="openUploaded" />
  </q-page>
</template>

<style scoped>
.resumes-page {
  padding-bottom: 84px;
}
.resume-item {
  display: flex;
  align-items: center;
  padding-right: 12px;
  background: var(--app-surface);
}
.resume-link {
  flex: 1;
  min-width: 0;
  min-height: 66px;
}
.resume-empty {
  color: var(--app-muted);
  padding: 20px 8px;
  text-align: center;
}
</style>
