<script setup lang="ts">
import { mdiFilePdfBox, mdiPencilOutline, mdiPlay } from '@mdi/js'
import { LocalStorage, useQuasar } from 'quasar'
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'

import { api, type CVProfile, type CVUploaded, type SessionConfig } from '@/api/client'
import { describeError } from '@/api/errors'
import CvProfileDialog from '@/components/CvProfileDialog.vue'

const STORAGE_KEY = 'mockint.setup'
const SUGGESTED_SCOPE = [
  'python',
  'postgres',
  'system design',
  'kafka',
  'docker',
  'kubernetes',
  'backend',
  'algorithms',
]

type TechLevel = SessionConfig['tech_level']
type LanguageLevel = SessionConfig['language_level']
type Duration = SessionConfig['duration_min']

interface Draft {
  scope: string[]
  tech_level: TechLevel
  language_level: LanguageLevel
  duration_min: Duration
}

const saved = LocalStorage.getItem<Draft>(STORAGE_KEY)
const scope = ref<string[]>(saved?.scope ?? ['backend', 'postgres'])
const techLevel = ref<TechLevel>(saved?.tech_level ?? 'middle')
const languageLevel = ref<LanguageLevel>(saved?.language_level ?? 'B1')
const duration = ref<Duration>(saved?.duration_min ?? 15)

const $q = useQuasar()
const router = useRouter()

const cv = ref<CVUploaded | null>(null)
const file = ref<File | null>(null)
const uploading = ref(false)
const parsing = ref(false)
const savingProfile = ref(false)
const profileDialog = ref(false)
const starting = ref(false)

const scopeOptions = ref(SUGGESTED_SCOPE)
const canStart = computed(() => scope.value.length > 0 && !uploading.value && !starting.value)

function filterScope(val: string, update: (fn: () => void) => void): void {
  update(() => {
    const needle = val.toLowerCase()
    scopeOptions.value = SUGGESTED_SCOPE.filter((s) => s.includes(needle))
  })
}

async function upload(picked: File | null): Promise<void> {
  cv.value = null
  if (!picked) {
    return
  }
  uploading.value = true
  const body = new FormData()
  body.append('file', picked)
  const { data, error } = await api.POST('/api/cv', {
    body: body as unknown as { file: string },
    // openapi-fetch must not serialise FormData as JSON.
    bodySerializer: (b) => b as unknown as FormData,
  })
  uploading.value = false
  if (data) {
    cv.value = data
    // A grade found in the CV is a better default than the one picked earlier.
    if (data.profile?.grade) {
      techLevel.value = data.profile.grade
    }
  } else {
    file.value = null
    $q.notify({ type: 'negative', message: describeError(error, 'Не удалось загрузить CV') })
  }
}

async function reparse(): Promise<void> {
  if (!cv.value) {
    return
  }
  parsing.value = true
  const { data, error } = await api.POST('/api/cv/{cv_id}/parse', {
    params: { path: { cv_id: cv.value.cv_id } },
  })
  parsing.value = false
  if (data) {
    cv.value = data
  } else {
    $q.notify({ type: 'negative', message: describeError(error) })
  }
}

async function saveProfile(profile: CVProfile): Promise<void> {
  if (!cv.value) {
    return
  }
  savingProfile.value = true
  const { data, error } = await api.PUT('/api/cv/{cv_id}/profile', {
    params: { path: { cv_id: cv.value.cv_id } },
    body: profile,
  })
  savingProfile.value = false
  if (data) {
    cv.value = data
    profileDialog.value = false
    if (data.profile?.grade) {
      techLevel.value = data.profile.grade
    }
  } else {
    $q.notify({ type: 'negative', message: describeError(error) })
  }
}

async function start(): Promise<void> {
  starting.value = true
  const draft: Draft = {
    scope: scope.value,
    tech_level: techLevel.value,
    language_level: languageLevel.value,
    duration_min: duration.value,
  }
  LocalStorage.set(STORAGE_KEY, draft)
  const { data, error } = await api.POST('/api/sessions', {
    body: {
      config: { ...draft, interview_language: 'en', mode: 'realism' },
      cv_id: cv.value?.cv_id ?? null,
    },
  })
  starting.value = false
  if (data) {
    await router.push({ name: 'session', params: { id: data.session_id } })
  } else {
    $q.notify({ type: 'negative', message: describeError(error, 'Не удалось создать интервью') })
  }
}
</script>

<template>
  <q-page class="app-page">
    <div class="text-h6 q-mb-md">Новое интервью</div>

    <q-card flat bordered class="q-mb-md">
      <q-card-section class="q-gutter-y-md">
        <q-select
          v-model="scope"
          label="О чём спрашивать"
          outlined
          multiple
          use-chips
          use-input
          new-value-mode="add-unique"
          :options="scopeOptions"
          hint="Технологии и темы. Свои — через Enter"
          @filter="filterScope"
        />

        <div>
          <div class="text-caption text-grey-7 q-mb-xs">На какую позицию</div>
          <q-btn-toggle
            v-model="techLevel"
            spread
            no-caps
            unelevated
            toggle-color="primary"
            :options="[
              { label: 'Junior', value: 'junior' },
              { label: 'Middle', value: 'middle' },
              { label: 'Senior', value: 'senior' },
              { label: 'Lead', value: 'lead' },
            ]"
          />
        </div>

        <div>
          <div class="text-caption text-grey-7 q-mb-xs">Ваш английский (CEFR)</div>
          <q-btn-toggle
            v-model="languageLevel"
            spread
            no-caps
            unelevated
            toggle-color="primary"
            :options="['A2', 'B1', 'B2', 'C1', 'C2'].map((v) => ({ label: v, value: v }))"
          />
        </div>

        <div>
          <div class="text-caption text-grey-7 q-mb-xs">Длительность</div>
          <q-btn-toggle
            v-model="duration"
            spread
            no-caps
            unelevated
            toggle-color="primary"
            :options="[
              { label: '15 мин', value: 15 },
              { label: '30 мин', value: 30 },
              { label: '45 мин', value: 45 },
            ]"
          />
        </div>
      </q-card-section>
    </q-card>

    <q-card flat bordered class="q-mb-md">
      <q-card-section>
        <div class="text-subtitle1">CV <span class="text-grey-6">(необязательно)</span></div>
        <div class="text-body2 text-grey-7 q-mb-sm">
          С резюме интервьюер задаёт вопросы по вашему опыту. PDF с текстом, не скан.
        </div>
        <q-file
          v-model="file"
          outlined
          accept=".pdf,application/pdf"
          label="Выбрать PDF"
          :loading="uploading"
          clearable
          @update:model-value="upload"
        >
          <template #prepend><q-icon :name="mdiFilePdfBox" /></template>
        </q-file>

        <div v-if="cv" class="q-mt-md">
          <template v-if="cv.profile">
            <div class="row items-center q-gutter-xs q-mb-xs">
              <q-chip v-if="cv.profile.grade" color="primary" text-color="white" dense>
                {{ cv.profile.grade }}
              </q-chip>
              <q-chip v-if="cv.profile.years_experience != null" dense>
                {{ cv.profile.years_experience }} лет
              </q-chip>
              <q-chip v-for="tech in cv.profile.stack ?? []" :key="tech" dense outline>
                {{ tech }}
              </q-chip>
            </div>
            <div v-if="cv.profile.summary" class="text-body2 text-grey-8">
              {{ cv.profile.summary }}
            </div>
            <q-btn
              flat
              no-caps
              dense
              class="q-mt-sm"
              :icon="mdiPencilOutline"
              label="Поправить профиль"
              @click="profileDialog = true"
            />
          </template>
          <q-banner v-else dense class="bg-grey-3" rounded>
            Резюме загружено, но разобрать его не получилось. Интервью можно начать и так.
            <template #action>
              <q-btn flat no-caps label="Разобрать снова" :loading="parsing" @click="reparse" />
            </template>
          </q-banner>
        </div>
      </q-card-section>
    </q-card>

    <q-btn
      color="primary"
      size="lg"
      class="full-width"
      no-caps
      unelevated
      :icon="mdiPlay"
      label="Начать интервью"
      :disable="!canStart"
      :loading="starting"
      @click="start"
    />

    <CvProfileDialog
      v-model="profileDialog"
      :profile="cv?.profile ?? null"
      :saving="savingProfile"
      @save="saveProfile"
    />
  </q-page>
</template>
