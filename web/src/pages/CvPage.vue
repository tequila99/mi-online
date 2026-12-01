<script setup lang="ts">
import { mdiArrowLeft, mdiCheck, mdiClose, mdiDownload, mdiPencilOutline, mdiPlus } from '@mdi/js'
import { exportFile } from 'quasar'
import { computed, shallowRef, watch } from 'vue'
import { useI18n } from 'vue-i18n'

import { api, type CVUploaded } from '@/api/client'
import { usePlatform } from '@/composables/platform'
import { useNotify } from '@/composables/useHaptics'

const { t } = useI18n()
const inlineBack = !usePlatform().backButton.available

const props = defineProps<{ id: string }>()
const notify = useNotify()
const cv = shallowRef<CVUploaded>()
const tags = shallowRef<string[]>([])
const overview = computed(() =>
  cv.value?.profile?.summary?.trim().split(/\n[ \t]*\r?\n+/).filter(Boolean) ?? [],
)
const newTag = shallowRef('')
const loading = shallowRef(true)
const saving = shallowRef(false)
const downloading = shallowRef(false)
const error = shallowRef('')
const tagError = shallowRef('')
const editingTitle = shallowRef(false)
const titleDraft = shallowRef('')
const savingTitle = shallowRef(false)
const titleError = shallowRef('')
const dirty = computed(() => cv.value && JSON.stringify(tags.value) !== JSON.stringify(cv.value.tags))

watch(() => props.id, async (id, _, onCleanup) => {
  const controller = new AbortController()
  onCleanup(() => controller.abort())
  cv.value = undefined
  tags.value = []
  newTag.value = ''
  tagError.value = ''
  editingTitle.value = false
  savingTitle.value = false
  titleError.value = ''
  saving.value = false
  downloading.value = false
  loading.value = true
  error.value = ''
  try {
    const { data, response } = await api.GET('/api/cv/{cv_id}', {
      params: { path: { cv_id: id } },
      signal: controller.signal,
    })
    if (controller.signal.aborted) return
    if (data) {
      cv.value = data
      tags.value = data.tags
    } else {
      error.value = response.status === 404 ? t('resumes.notFound') : t('resumes.detailFailed')
    }
  } catch {
    if (!controller.signal.aborted) error.value = t('resumes.detailFailed')
  } finally {
    if (!controller.signal.aborted) loading.value = false
  }
}, { immediate: true })

function editTitle(): void {
  if (!cv.value) return
  titleDraft.value = cv.value.title
  titleError.value = ''
  editingTitle.value = true
}

function cancelTitle(): void {
  if (!savingTitle.value) editingTitle.value = false
}

function submitTitleOnEnter(event: KeyboardEvent): void {
  if (event.isComposing) return
  event.preventDefault()
  void saveTitle()
}

async function saveTitle(): Promise<void> {
  if (savingTitle.value || !cv.value) return
  const title = titleDraft.value.trim()
  if (!title) {
    titleError.value = t('resumes.titleRequired')
    return
  }
  if (title === cv.value.title) {
    cancelTitle()
    return
  }

  const id = props.id
  savingTitle.value = true
  titleError.value = ''
  try {
    const { data } = await api.PATCH('/api/cv/{cv_id}/title', {
      params: { path: { cv_id: id } },
      body: { title },
    })
    if (id !== props.id || !cv.value) return
    if (!data) throw new Error('Could not save title')
    cv.value = { ...cv.value, title: data.title }
    editingTitle.value = false
  } catch {
    if (id === props.id) titleError.value = t('resumes.titleSaveFailed')
  } finally {
    if (id === props.id) savingTitle.value = false
  }
}

function addTag(): void {
  if (!newTag.value.trim() || saving.value) return
  const tag = newTag.value.trim()
  if (tags.value.some((value) => value.toLowerCase() === tag.toLowerCase())) {
    tagError.value = t('resumes.duplicateTag')
    return
  }
  if (tags.value.length >= 50) {
    tagError.value = t('resumes.tagLimit')
    return
  }
  tags.value = [...tags.value, tag]
  newTag.value = ''
  tagError.value = ''
}

function removeTag(index: number): void {
  if (saving.value) return
  tags.value = tags.value.filter((_, current) => index !== current)
  tagError.value = ''
}

async function saveTags(): Promise<void> {
  if (saving.value || !dirty.value) return
  const id = props.id
  saving.value = true
  tagError.value = ''
  try {
    const { data } = await api.PATCH('/api/cv/{cv_id}/tags', {
      params: { path: { cv_id: id } },
      body: { tags: tags.value },
    })
    if (id !== props.id) return
    if (!data) throw new Error('Could not save tags')
    if (cv.value) cv.value = { ...cv.value, tags: data.tags }
    tags.value = data.tags
  } catch {
    if (id === props.id) tagError.value = t('resumes.tagSaveFailed')
  } finally {
    if (id === props.id) saving.value = false
  }
}

async function download(): Promise<void> {
  if (!cv.value || downloading.value) return
  const id = props.id
  const filename = cv.value.filename
  downloading.value = true
  try {
    const { data } = await api.GET('/api/cv/{cv_id}/file', {
      params: { path: { cv_id: id } },
      parseAs: 'blob',
    })
    if (id !== props.id) return
    if (!data || exportFile(filename, data, 'application/pdf') !== true) {
      throw new Error('Could not download PDF')
    }
    notify({ message: t('resumes.downloadHint') })
  } catch {
    if (id === props.id) notify({ type: 'negative', message: t('resumes.downloadFailed') })
  } finally {
    if (id === props.id) downloading.value = false
  }
}
</script>

<template>
  <q-page class="app-page">
    <q-spinner v-if="loading" :aria-label="t('resumes.loading')" />
    <q-banner v-else-if="error" class="bg-negative text-white" rounded>{{ error }}</q-banner>
    <template v-else-if="cv">
      <div class="cv-header q-mb-md" :class="{ 'cv-header--back': inlineBack }">
        <q-btn
          v-if="inlineBack" flat round dense :icon="mdiArrowLeft" :to="{ name: 'resumes' }"
          :aria-label="t('resumes.back')"
        >
          <q-tooltip>{{ t('resumes.back') }}</q-tooltip>
        </q-btn>
        <div>
          <q-form v-if="editingTitle" @submit="saveTitle">
            <div class="cv-title-row">
              <q-input
                v-model="titleDraft"
                class="cv-title-input"
                type="textarea" autogrow dense autofocus maxlength="255"
                :aria-label="t('resumes.title')"
                :disable="savingTitle"
                @keydown.enter="submitTitleOnEnter"
                @keydown.esc.prevent="cancelTitle"
              />
              <q-btn flat round dense :icon="mdiCheck" type="submit" :aria-label="t('resumes.saveTitle')" :loading="savingTitle">
                <q-tooltip>{{ t('resumes.saveTitle') }}</q-tooltip>
              </q-btn>
              <q-btn flat round dense :icon="mdiClose" :aria-label="t('resumes.cancelEdit')" :disable="savingTitle" @click="cancelTitle">
                <q-tooltip>{{ t('resumes.cancelEdit') }}</q-tooltip>
              </q-btn>
            </div>
            <p v-if="titleError" class="text-negative q-mt-sm q-mb-none" role="alert">{{ titleError }}</p>
          </q-form>
          <div v-else class="cv-title-row cv-title-row--display">
            <h2 class="text-h6 q-my-none cv-title">{{ cv.title }}</h2>
            <q-btn flat round dense :icon="mdiPencilOutline" :aria-label="t('resumes.editTitle')" @click="editTitle">
              <q-tooltip>{{ t('resumes.editTitle') }}</q-tooltip>
            </q-btn>
          </div>
        </div>
      </div>

      <q-card flat bordered class="q-mb-md">
        <q-card-section>
          <h2 class="text-subtitle1 q-mt-none q-mb-sm">{{ t('resumes.overview') }}</h2>
          <div v-if="overview.length" class="cv-overview" lang="en">
            <p v-for="(paragraph, index) in overview" :key="index">{{ paragraph }}</p>
          </div>
          <p v-else class="q-mb-none">{{ t('resumes.overviewEmpty') }}</p>
        </q-card-section>
      </q-card>

      <q-card flat bordered class="q-mb-md">
        <q-card-section>
          <h2 class="text-subtitle1 q-mt-none q-mb-sm">{{ t('resumes.tags') }}</h2>
          <div v-if="tags.length" class="row q-mb-md">
            <q-chip
              v-for="(tag, index) in tags"
              :key="`${index}-${tag}`"
              :removable="!saving"
              :remove-aria-label="t('resumes.removeTag', { tag })"
              @remove="removeTag(index)"
            >{{ tag }}</q-chip>
          </div>
          <q-form class="row items-start q-gutter-sm" @submit="addTag">
            <q-input
              v-model="newTag"
              outlined dense maxlength="80" :label="t('resumes.newTag')"
              class="col" :disable="saving"
            />
            <q-btn flat dense :icon="mdiPlus" type="submit" :aria-label="t('resumes.addTag')" :disable="!newTag.trim() || saving">
              <q-tooltip>{{ t('resumes.addTag') }}</q-tooltip>
            </q-btn>
          </q-form>
          <p v-if="tagError" class="text-negative q-mt-sm q-mb-none" role="alert">{{ tagError }}</p>
          <q-btn
            v-if="dirty"
            class="q-mt-md app-action"
            unelevated no-caps :label="t('resumes.saveTags')"
            :loading="saving"
            @click="saveTags"
          />
        </q-card-section>
      </q-card>

      <q-btn
        outline no-caps class="app-action-outline" :icon="mdiDownload" :label="t('resumes.download')"
        :loading="downloading" @click="download"
      />
    </template>
  </q-page>
</template>

<style scoped>
.cv-header {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  align-items: start;
  gap: 8px;
}
.cv-header--back {
  grid-template-columns: 34px minmax(0, 1fr);
}

.cv-title-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 34px 34px;
  align-items: center;
  gap: 8px;
}
.cv-title-row--display .q-btn {
  grid-column: 3;
}
.cv-title,
.cv-title-input :deep(.q-field__native) {
  font-family: 'Onest Variable', system-ui, sans-serif;
  font-size: clamp(24px, 4vw, 32px);
  font-weight: 650;
  line-height: 1.25;
  letter-spacing: inherit;
  color: var(--app-text);
}
.cv-title-input :deep(.q-field__control),
.cv-title-input :deep(.q-field__native) {
  min-height: 0;
}
.cv-title-input :deep(.q-field__control-container),
.cv-title-input :deep(.q-field__native) {
  padding: 0;
}
.cv-title-input :deep(.q-field__native) {
  overflow-wrap: anywhere;
}
.cv-title-input :deep(.q-field__control::after) {
  height: 1px;
}
.cv-title,
.cv-overview {
  overflow-wrap: anywhere;
}
.cv-overview p {
  margin: 0;
  text-align: justify;
  text-indent: 1.25em;
  line-height: 1.75;
  hyphens: auto;
}
.cv-overview p + p {
  margin-top: 0.6em;
}
</style>
