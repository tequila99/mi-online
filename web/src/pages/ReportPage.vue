<script setup lang="ts">
import { mdiArrowDown, mdiArrowUp, mdiEqual, mdiRefresh } from '@mdi/js'
import { useInterval, useQuasar } from 'quasar'
import { computed, onMounted, ref } from 'vue'

import { api, type Report } from '@/api/client'
import { describeError } from '@/api/errors'
import AnswerCard from '@/components/AnswerCard.vue'
import ScoreBar from '@/components/ScoreBar.vue'
import { REPORT_STATUS_LABELS, formatDateTime } from '@/shared/format'

const props = defineProps<{ id: string }>()
const $q = useQuasar()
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

const waiting = computed(() => status.value === 'pending' || status.value === 'running')

const AXES = [
  ['grammar', 'Грамматика'],
  ['vocabulary', 'Лексика'],
  ['appropriateness', 'Уместность'],
  ['fluency', 'Беглость'],
] as const

async function loadReport(): Promise<void> {
  const { data, error: err } = await api.GET('/api/reports/{session_id}', {
    params: { path: { session_id: props.id } },
  })
  if (data) {
    report.value = data
  } else {
    error.value = describeError(err, 'Не удалось загрузить отчёт')
  }
}

async function refresh(): Promise<void> {
  const { data, error: err, response } = await api.GET('/api/reports/{session_id}/status', {
    params: { path: { session_id: props.id } },
  })
  if (!data) {
    if (response.status === 404 && ++notFoundPolls <= MAX_NOT_FOUND_POLLS) {
      status.value = 'pending'
      return
    }
    removeInterval()
    error.value = response.status === 404 ? 'Отчёта по этому интервью нет' : describeError(err)
    return
  }
  notFoundPolls = 0
  status.value = data.status
  if (data.status === 'ready') {
    removeInterval()
    await loadReport()
  } else if (data.status === 'failed') {
    removeInterval()
  }
}

async function rerun(): Promise<void> {
  const { error: err } = await api.POST('/api/reports/{session_id}/evaluate', {
    params: { path: { session_id: props.id } },
  })
  if (err) {
    $q.notify({ type: 'negative', message: describeError(err) })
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
    <q-btn flat no-caps label="← Все отчёты" :to="{ name: 'reports' }" class="q-mb-sm" />

    <div v-if="loading" class="flex flex-center q-pa-xl"><q-spinner size="32px" /></div>

    <q-banner v-else-if="error" class="bg-negative text-white" rounded>{{ error }}</q-banner>

    <q-card v-else-if="waiting" flat bordered class="text-center q-pa-lg">
      <q-spinner-dots size="40px" color="primary" />
      <div class="text-subtitle1 q-mt-md">{{ REPORT_STATUS_LABELS[status] }}…</div>
      <div class="text-body2 text-grey-7">
        Отчёт строится, обычно это занимает меньше минуты. Страницу можно не закрывать.
      </div>
    </q-card>

    <q-card v-else-if="status === 'failed'" flat bordered class="q-pa-lg">
      <div class="text-subtitle1">Отчёт не удалось построить</div>
      <div class="text-body2 text-grey-7 q-my-sm">
        Так бывает, если в интервью не было ответов или оценка не получилась. Можно попробовать
        ещё раз.
      </div>
      <q-btn color="primary" no-caps :icon="mdiRefresh" label="Оценить заново" @click="rerun" />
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
            <div class="text-subtitle1">Уровень языка по итогам интервью</div>
            <div class="text-caption text-grey-7">
              {{ formatDateTime(report.meta.created_at) }}
            </div>
            <q-chip v-if="report.meta.partial" dense color="warning" text-color="dark">
              Неполное интервью
            </q-chip>
          </div>
        </q-card-section>
        <q-card-section v-if="progress" class="q-pt-none">
          <div class="text-body2">
            <q-icon :name="changeIcon" :color="changeColor" />
            <template v-if="progress.previous_cefr">
              Раньше был {{ progress.previous_cefr }}
              <span v-if="progress.cefr_change === 'up'"> — вы выросли</span>
              <span v-else-if="progress.cefr_change === 'same'"> — уровень держится</span>
            </template>
            <span class="text-grey-7"> · сравнение с {{ progress.sessions_compared }} пред.</span>
          </div>
          <div v-for="t in progress.topics" :key="t.topic" class="text-caption text-grey-8">
            {{ t.topic }}: {{ t.previous_score }} → {{ t.current_score }}
          </div>
        </q-card-section>
      </q-card>

      <q-card flat bordered class="q-mb-md">
        <q-card-section>
          <div class="text-h6 q-mb-md">Язык</div>
          <ScoreBar
            v-for="[key, label] in AXES"
            :key="key"
            :label="label"
            :score="report.language[key].score"
            :comment="report.language[key].comment"
          />
        </q-card-section>
      </q-card>

      <q-card v-if="report.technical.length" flat bordered class="q-mb-md">
        <q-card-section>
          <div class="text-h6 q-mb-md">Техническая часть</div>
          <ScoreBar
            v-for="topic in report.technical"
            :key="topic.topic"
            :label="topic.topic"
            :score="topic.score"
            :comment="topic.comment"
          />
        </q-card-section>
      </q-card>

      <div class="text-h6 q-mb-sm">Ваши ответы</div>
      <AnswerCard v-for="(a, i) in report.answers" :key="a.turn_seq" :answer="a" :index="i" />
      <div class="q-mt-md text-center">
        <q-btn flat no-caps :icon="mdiRefresh" label="Оценить заново" @click="rerun" />
      </div>
    </template>
  </q-page>
</template>
