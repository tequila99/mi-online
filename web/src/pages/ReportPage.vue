<script setup lang="ts">
import { mdiArrowDown, mdiArrowLeft, mdiArrowUp, mdiCog, mdiEqual, mdiRefresh } from '@mdi/js'
import { useInterval } from 'quasar'
import { computed, onMounted, onScopeDispose, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'

import { api, type Report } from '@/api/client'
import { describeError } from '@/api/errors'
import AnswerCard from '@/components/AnswerCard.vue'
import ScoreBar from '@/components/ScoreBar.vue'
import { usePlatform } from '@/composables/platform'
import { useHaptics, useNotify } from '@/composables/useHaptics'
import { useWordingPlayback } from '@/features/report/useWordingPlayback'
import { categoryLabel } from '@/features/report/highlight'
import { formatDateTime, reportStatusLabel } from '@/shared/format'
import { useAuthStore } from '@/stores/auth'

const { t } = useI18n()
const haptics = useHaptics()
const inlineBack = !usePlatform().backButton.available

const props = defineProps<{ id: string }>()
const auth = useAuthStore()
const downloading = ref(false)
const notify = useNotify()
const { registerInterval, removeInterval } = useInterval()

const POLL_MS = 2500
// Right after "end interview" the agent is still closing the session, so the report row may
// not exist yet: tolerate 404 for a while before declaring that there is no report.
const MAX_NOT_FOUND_POLLS = 12
let notFoundPolls = 0
const status = ref<string>('pending')
const report = ref<Report | null>(null)
const error = ref('')
const loading = ref(true)
const answersOpen = ref(false)
const { active, playing, loading: wordingLoading, toggle, stop } = useWordingPlayback(() => {
  notify({ type: 'negative', message: t('reports.playbackFailed') })
})
watch([answersOpen, report, () => props.id], stop)

const waiting = computed(() => status.value === 'pending' || status.value === 'running')

const AXES = ['grammar', 'vocabulary', 'appropriateness', 'fluency'] as const

let disposed = false
onScopeDispose(() => { disposed = true })

async function loadReport(id: string): Promise<boolean> {
  const { data, error: err } = await api.GET('/api/reports/{session_id}', {
    params: { path: { session_id: id } },
  })
  if (disposed || id !== props.id) return false
  if (data) {
    report.value = data
    return true
  }
  error.value = describeError(err, t('reports.loadFailed'))
  return false
}

async function refresh(): Promise<void> {
  const id = props.id
  const { data, error: err, response } = await api.GET('/api/reports/{session_id}/status', {
    params: { path: { session_id: id } },
  })
  if (disposed || id !== props.id || status.value === 'ready') return
  if (!data) {
    if (response.status === 404 && ++notFoundPolls <= MAX_NOT_FOUND_POLLS) {
      status.value = 'pending'
      return
    }
    removeInterval()
    error.value = response.status === 404 ? t('reports.notFound') : describeError(err)
    return
  }
  notFoundPolls = 0
  status.value = data.status
  if (data.status === 'ready') {
    removeInterval()
    const wasWaiting = !loading.value
    if (await loadReport(id) && wasWaiting) haptics.notify('success')
  } else if (data.status === 'failed') {
    removeInterval()
  }
}

async function downloadDiagnostics(includeTranscript: boolean): Promise<void> {
  downloading.value = true
  try {
    const { data, error: err } = await api.GET('/api/sessions/{session_id}/diagnostics', {
      params: { path: { session_id: props.id }, query: { include_transcript: includeTranscript } },
      parseAs: 'blob',
    })
    if (!data) {
      notify({ type: 'negative', message: describeError(err, t('reports.downloadFailed')) })
      return
    }
    const url = URL.createObjectURL(data)
    const link = document.createElement('a')
    link.href = url
    link.download = `diagnostics-${props.id}${includeTranscript ? '-transcript' : ''}.json`
    link.click()
    URL.revokeObjectURL(url)
  } catch {
    notify({ type: 'negative', message: t('reports.downloadFailed') })
  } finally {
    downloading.value = false
  }
}

async function rerun(): Promise<void> {
  const { error: err } = await api.POST('/api/reports/{session_id}/evaluate', {
    params: { path: { session_id: props.id } },
  })
  if (err) {
    notify({ type: 'negative', message: describeError(err) })
    return
  }
  status.value = 'pending'
  report.value = null
  registerInterval(refresh, POLL_MS)
}

onMounted(async () => {
  await refresh()
  loading.value = false
  if (waiting.value && !error.value) {
    registerInterval(refresh, POLL_MS)
  }
})

const progress = computed(() => report.value?.progress ?? null)
const changeIcon = computed(() =>
  progress.value?.cefr_change === 'up'
    ? mdiArrowUp
    : progress.value?.cefr_change === 'down'
      ? mdiArrowDown
      : mdiEqual,
)
const changeColor = computed(() =>
  progress.value?.cefr_change === 'up'
    ? 'positive'
    : progress.value?.cefr_change === 'down'
      ? 'negative'
      : 'grey-7',
)
</script>

<template>
  <q-page class="app-page">
    <div class="row items-center justify-between q-mb-sm">
      <q-btn v-if="inlineBack" flat no-caps :icon="mdiArrowLeft" :label="t('reports.back')" :to="{ name: 'interviews' }" class="app-back" />
      <q-btn
        v-if="auth.diagnostics"
        flat
        round
        :icon="mdiCog"
        :aria-label="t('reports.debug')"
        :loading="downloading"
      >
        <q-tooltip>{{ t('reports.debug') }}</q-tooltip>
        <q-menu anchor="bottom right" self="top right">
          <q-list style="min-width: 220px">
            <q-item v-close-popup clickable @click="downloadDiagnostics(false)">
              <q-item-section>{{ t('reports.downloadMetrics') }}</q-item-section>
            </q-item>
            <q-item v-close-popup clickable @click="downloadDiagnostics(true)">
              <q-item-section>{{ t('reports.downloadWithTranscript') }}</q-item-section>
            </q-item>
          </q-list>
        </q-menu>
      </q-btn>
    </div>

    <div v-if="loading" class="flex flex-center q-pa-xl"><q-spinner size="32px" /></div>

    <q-banner v-else-if="error" class="bg-negative text-white" rounded>{{ error }}</q-banner>

    <q-card v-else-if="waiting" flat bordered class="text-center q-pa-lg">
      <q-spinner-dots size="40px" color="primary" />
      <div class="text-subtitle1 q-mt-md">{{ reportStatusLabel(status) }}…</div>
      <div class="text-body2 text-grey-7">
        {{ t('reports.waiting') }}
      </div>
    </q-card>

    <q-card v-else-if="status === 'failed'" flat bordered class="q-pa-lg">
      <div class="text-subtitle1">{{ t('reports.generationFailed') }}</div>
      <div class="text-body2 text-grey-7 q-my-sm">
        {{ t('reports.generationHint') }}
      </div>
      <q-btn unelevated class="app-action" no-caps :icon="mdiRefresh" :label="t('reports.rerun')" @click="rerun" />
    </q-card>

    <template v-else-if="report">
      <q-card flat bordered class="q-mb-md">
        <q-card-section class="row items-center q-col-gutter-md no-wrap">
          <div class="col-auto">
            <q-avatar color="primary" text-color="white" size="72px" font-size="28px">
              {{ report.language.cefr }}
            </q-avatar>
          </div>
          <div class="col">
            <div class="text-subtitle1">{{ t('reports.languageResult') }}</div>
            <div class="text-caption text-grey-7">
              {{ formatDateTime(report.meta.created_at) }}
            </div>
            <q-chip v-if="report.meta.partial" dense color="warning" text-color="dark">
              {{ t('reports.incomplete') }}
            </q-chip>
          </div>
        </q-card-section>
        <q-card-section v-if="progress" class="q-pt-none">
          <div class="text-body2">
            <q-icon :name="changeIcon" :color="changeColor" />
            <template v-if="progress.previous_cefr">
              {{ t('reports.previousLevel', { level: progress.previous_cefr }) }}
              <span v-if="progress.cefr_change === 'up'"> — {{ t('reports.levelUp') }}</span>
              <span v-else-if="progress.cefr_change === 'same'"> — {{ t('reports.levelSame') }}</span>
            </template>
            <span class="text-grey-7"> · {{ t('reports.comparison', progress.sessions_compared) }}</span>
          </div>
          <div v-for="topic in progress.topics" :key="topic.topic" class="text-caption text-grey-8">
            {{ topic.topic }}: {{ topic.previous_score }} → {{ topic.current_score }}
          </div>
        </q-card-section>
      </q-card>

      <q-card flat bordered class="q-mb-md">
        <q-card-section>
          <div class="text-h6 q-mb-md">{{ t('reports.language') }}</div>
          <ScoreBar
            v-for="axis in AXES"
            :key="axis"
            :label="categoryLabel(axis)"
            :score="report.language[axis].score"
            :comment="report.language[axis].comment"
          />
        </q-card-section>
      </q-card>

      <q-card v-if="report.technical.length" flat bordered class="q-mb-md">
        <q-card-section>
          <div class="text-h6 q-mb-md">{{ t('reports.technical') }}</div>
          <ScoreBar
            v-for="topic in report.technical"
            :key="topic.topic"
            :label="topic.topic"
            :score="topic.score"
            :comment="topic.comment"
          />
        </q-card-section>
      </q-card>

      <q-card v-if="report.answers.length" flat bordered class="q-mb-md">
        <q-expansion-item
          v-model="answersOpen"
          :label="t('reports.answers')"
          :caption="String(report.answers.length)"
          header-class="q-px-md q-py-sm text-subtitle1"
        >
          <div v-if="answersOpen" class="q-px-md q-pb-sm">
            <AnswerCard
              v-for="(a, i) in report.answers"
              :key="a.turn_seq"
              :answer="a"
              :index="i"
              :playing="active === a.turn_seq && playing"
              :loading="active === a.turn_seq && wordingLoading"
              @playback="toggle(props.id, a.turn_seq)"
            />
          </div>
        </q-expansion-item>
      </q-card>
      <div class="q-mt-md text-center">
        <q-btn flat no-caps :icon="mdiRefresh" :label="t('reports.rerun')" @click="rerun" />
      </div>
    </template>
  </q-page>
</template>
