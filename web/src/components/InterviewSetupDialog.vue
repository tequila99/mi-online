<script setup lang="ts">
import { blockedMessage, isBlockedError } from '@/features/interviews/blocked'
import { mdiClose, mdiFileDocumentOutline, mdiPlay } from '@mdi/js'
import { LocalStorage } from 'quasar'
import { computed, inject, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'

import { api, type Schemas, type SessionConfig } from '@/api/client'
import { describeError } from '@/api/errors'
import { useHaptics, useNotify } from '@/composables/useHaptics'
import { usePrimaryAction } from '@/composables/usePrimaryAction'
import { useProfileStore } from '@/stores/profile'
import { DURATION_STEP_MIN, isQuotaError, quotaMessage, resetTime } from '@/features/interviews/quota'
import { removedResumeKey } from '@/features/cv/useResumeDeletion'

const { t } = useI18n()
const haptics = useHaptics()
const profile = useProfileStore()
const durationMax = computed(() => Math.max(DURATION_STEP_MIN, profile.allowedMax))

const open = defineModel<boolean>({ required: true })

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
const title = ref('')
const hintsEnabled = ref(false)
const scope = ref<string[]>(saved?.scope ?? ['backend', 'postgres'])
const techLevel = ref<TechLevel>(saved?.tech_level ?? 'middle')
const languageLevel = ref<LanguageLevel>(saved?.language_level ?? 'B1')
const preferredDuration = ref<Duration>(saved?.duration_min ?? 15)
const duration = computed({
  get: () => Math.min(preferredDuration.value, durationMax.value),
  set: (value: Duration) => { preferredDuration.value = value },
})

const techLevels: TechLevel[] = ['junior', 'middle', 'senior', 'lead']
const techLevelLabels = ['Junior', 'Middle', 'Senior', 'Lead']
const languageLevels: LanguageLevel[] = ['A2', 'B1', 'B2', 'C1', 'C2']

// Keep endpoint labels inside the track instead of centering them over its edges.
function levelMarkers(labels: string[]) {
  return labels.map((label, value) => ({
    value,
    label,
    style: value === 0
      ? { transform: 'translateX(0)' }
      : value === labels.length - 1 ? { transform: 'translateX(-100%)' } : {},
  }))
}
const techMarkers = levelMarkers(techLevelLabels)
const languageMarkers = levelMarkers(languageLevels)
const durationMarkers = computed(() => durationMax.value === DURATION_STEP_MIN ? [
  { value: DURATION_STEP_MIN, label: t('interviews.minutes', { count: DURATION_STEP_MIN }) },
] : [
  { value: DURATION_STEP_MIN, label: t('interviews.minutes', { count: DURATION_STEP_MIN }), style: { transform: 'translateX(0)' } },
  { value: durationMax.value, label: t('interviews.minutes', { count: durationMax.value }), style: { transform: 'translateX(-100%)' } },
])
const techLevelIndex = computed({
  get: () => techLevels.indexOf(techLevel.value),
  set: (index: number) => { techLevel.value = techLevels[index]! },
})
const languageLevelIndex = computed({
  get: () => languageLevels.indexOf(languageLevel.value),
  set: (index: number) => { languageLevel.value = languageLevels[index]! },
})

const notify = useNotify()
const router = useRouter()
const route = useRoute()

const selectedCv = ref<string | null>(null)
const resumes = ref<Schemas['CVSummary'][]>([])
const loadingResumes = ref(false)
const starting = ref(false)

const scopeOptions = ref(SUGGESTED_SCOPE)
const canStart = computed(() => scope.value.length > 0 && !starting.value && profile.canCreate)

const { inline } = usePrimaryAction(() => ({
  label: t('interviews.start'), enabled: canStart.value, loading: starting.value, onClick: start,
}))

async function loadResumes(): Promise<void> {
  loadingResumes.value = true
  try {
    const { data } = await api.GET('/api/cv')
    if (!data) throw new Error('CV list unavailable')
    resumes.value = data
    if (typeof route.query.cv === 'string' && data.some((cv) => cv.cv_id === route.query.cv)) {
      selectedCv.value = route.query.cv
    }
  } catch {
    notify({ type: 'negative', message: t('resumes.listFailed') })
  } finally {
    loadingResumes.value = false
  }
}

onMounted(loadResumes)

const removedResume = inject(removedResumeKey)
if (removedResume) {
  watch(removedResume, (id) => {
    resumes.value = resumes.value.filter((cv) => cv.cv_id !== id)
    if (selectedCv.value === id) selectedCv.value = null
  })
}
function filterScope(val: string, update: (fn: () => void) => void): void {
  update(() => {
    const needle = val.toLowerCase()
    scopeOptions.value = SUGGESTED_SCOPE.filter((s) => s.includes(needle))
  })
}

async function start(): Promise<void> {
  if (!canStart.value) return
  starting.value = true
  const draft: Draft = {
    scope: scope.value,
    tech_level: techLevel.value,
    language_level: languageLevel.value,
    duration_min: duration.value,
  }
  LocalStorage.set(STORAGE_KEY, draft)
  try {
    const { data, error, response } = await api.POST('/api/sessions', {
      body: {
        config: {
          ...draft,
          interview_language: 'en',
          mode: hintsEnabled.value ? 'learning' : 'realism',
          ...(title.value.trim() ? { title: title.value.trim() } : {}),
        },
        cv_id: selectedCv.value,
      },
    })
    if (data) {
      haptics.notify('success')
      await profile.refresh()
      open.value = false
      await router.push({ name: 'session', params: { id: data.session_id } })
    } else {
      if (isBlockedError(error)) {
        notify({ type: 'warning', message: blockedMessage(error) })
        return
      }
      if (isQuotaError(error)) {
        notify({ type: 'warning', message: quotaMessage(error) })
        await profile.refresh()
        return
      }
      if (selectedCv.value && response.status === 404) {
        await loadResumes()
        if (!resumes.value.some((cv) => cv.cv_id === selectedCv.value)) selectedCv.value = null
      }
      notify({ type: 'negative', message: describeError(error, t('interviews.createFailed')) })
    }
  } catch {
    notify({ type: 'negative', message: t('interviews.createRetry') })
  } finally {
    starting.value = false
  }
}
</script>

<template>
  <q-dialog
    v-model="open"
    :position="$q.screen.lt.sm ? 'bottom' : 'standard'"
    :persistent="starting"
    aria-labelledby="interview-dialog-title"
  >
    <q-card class="interview-dialog">
      <q-card-section class="interview-header row items-center no-wrap justify-between">
        <h2 id="interview-dialog-title" class="text-h6 q-my-none">{{ t('interviews.new') }}</h2>
        <q-btn flat round dense :icon="mdiClose" :aria-label="t('common.close')" :disable="starting" @click="open = false" />
      </q-card-section>
      <q-card-section class="app-form-stack">
        <p v-if="profile.quota" class="q-my-none">
          {{ profile.canCreate ? t('quota.remaining', { count: profile.quota.remaining_today_min }) : t('quota.exhausted', { time: resetTime(profile.quota.resets_at) }) }}
        </p>
        <q-input
          v-model="title"
          outlined dense maxlength="160"
          :label="t('interviews.title')"
          :hint="t('interviews.titleHint')"
        />
        <q-select
          v-model="scope"
          :label="t('interviews.topics')"
          outlined
          multiple
          use-chips
          use-input
          new-value-mode="add-unique"
          :options="scopeOptions"
          :hint="t('interviews.topicHint')"
          @filter="filterScope"
        />

        <div class="setup-slider">
          <div class="text-caption text-grey-7 q-mb-xs">{{ t('interviews.seniority') }}</div>
          <q-slider
            v-model="techLevelIndex"
            :min="0" :max="3" :step="1"
            dense snap markers :marker-labels="techMarkers"
            color="primary"
            :aria-label="t('interviews.seniority')"
            :aria-valuetext="techLevelLabels[techLevelIndex]"
          />
        </div>

        <div class="setup-slider">
          <div class="text-caption text-grey-7 q-mb-xs">{{ t('interviews.englishLevel') }}</div>
          <q-slider
            v-model="languageLevelIndex"
            :min="0" :max="4" :step="1"
            dense snap markers :marker-labels="languageMarkers"
            color="primary"
            :aria-label="t('interviews.englishLevel')"
            :aria-valuetext="languageLevel"
          />
        </div>

        <div class="setup-slider">
          <div class="text-caption text-grey-7 q-mb-xs">{{ t('interviews.duration') }}: {{ t('interviews.minutes', { count: duration }) }}</div>
          <q-slider
            v-model="duration"
            :min="DURATION_STEP_MIN" :max="durationMax" :step="DURATION_STEP_MIN" :disable="!profile.canCreate"
            dense snap markers :marker-labels="durationMarkers"
            color="primary"
            :aria-label="t('interviews.duration')"
            :aria-valuetext="t('interviews.minutes', { count: duration })"
          />
        </div>
      </q-card-section>
      <q-card-section class="cv-hints-row q-pt-none">
        <q-select
          v-model="selectedCv"
          class="cv-select"
          outlined dense clearable emit-value map-options
          :options="resumes"
          option-label="title"
          option-value="cv_id"
          :loading="loadingResumes"
          :label="`${t('resumes.choose')} ${t('common.optional')}`"
        >
          <template #prepend><q-icon :name="mdiFileDocumentOutline" /></template>
          <template #no-option>
            <q-item><q-item-section>{{ t('resumes.addViaMenu') }}</q-item-section></q-item>
          </template>
        </q-select>
        <q-toggle v-model="hintsEnabled" :label="t('interviews.enableHints')" />
      </q-card-section>
      <q-card-actions v-if="inline" class="q-pa-md q-pt-none app-bottom-actions">
        <q-btn
          size="lg" class="full-width app-action app-mobile-wide" no-caps unelevated
          :icon="mdiPlay" :label="t('interviews.start')"
          :disable="!canStart" :loading="starting" @click="start"
        />
      </q-card-actions>
    </q-card>
  </q-dialog>
</template>

<style scoped>
.interview-dialog {
  width: min(100%, 540px);
}
.interview-header {
  gap: 8px;
}
.setup-slider {
  padding-inline: 12px;
}
.setup-slider :deep(.q-slider__marker-labels) {
  white-space: nowrap;
}
.cv-hints-row {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}
.cv-select {
  flex: 1 1 180px;
  min-width: 0;
}
.q-dialog__inner--bottom .interview-dialog {
  width: 100%;
  max-width: none;
  border-radius: 16px 16px 0 0;
  padding-bottom: env(safe-area-inset-bottom);
}
</style>
