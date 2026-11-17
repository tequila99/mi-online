<script setup lang="ts">
import { mdiChevronRight } from '@mdi/js'
import { onMounted, ref } from 'vue'

import { api, type ReportSummary } from '@/api/client'
import { describeError } from '@/api/errors'
import { REPORT_STATUS_LABELS, formatDateTime } from '@/shared/format'

const reports = ref<ReportSummary[]>([])
const loading = ref(true)
const error = ref('')

async function load(): Promise<void> {
  loading.value = true
  error.value = ''
  const { data, error: err } = await api.GET('/api/reports')
  if (data) {
    reports.value = data
  } else {
    error.value = describeError(err, 'Не удалось загрузить отчёты')
  }
  loading.value = false
}

onMounted(load)

function statusColor(status: string): string {
  return status === 'ready' ? 'positive' : status === 'failed' ? 'negative' : 'grey-7'
}
</script>

<template>
  <q-page class="app-page">
    <div class="text-h6 q-mb-md">Отчёты</div>

    <q-banner v-if="error" class="bg-negative text-white q-mb-md" rounded>
      {{ error }}
      <template #action><q-btn flat label="Повторить" @click="load" /></template>
    </q-banner>

    <div v-if="loading" class="flex flex-center q-pa-xl"><q-spinner size="32px" /></div>

    <div v-else-if="!reports.length && !error" class="text-grey-7 text-center q-pa-xl">
      Отчётов пока нет. Они появляются после завершённого интервью.
    </div>

    <q-list v-else bordered separator class="rounded-borders">
      <q-item
        v-for="report in reports"
        :key="report.session_id"
        v-ripple
        clickable
        :to="{ name: 'report', params: { id: report.session_id } }"
      >
        <q-item-section avatar>
          <q-avatar v-if="report.cefr" color="primary" text-color="white" size="44px">
            {{ report.cefr }}
          </q-avatar>
          <q-avatar v-else color="grey-4" text-color="grey-7" size="44px">—</q-avatar>
        </q-item-section>
        <q-item-section>
          <q-item-label>{{ formatDateTime(report.created_at) }}</q-item-label>
          <q-item-label caption>
            <span :class="`text-${statusColor(report.status)}`">{{
              REPORT_STATUS_LABELS[report.status] ?? report.status
            }}</span>
            <span v-if="report.partial"> · неполный</span>
          </q-item-label>
        </q-item-section>
        <q-item-section side><q-icon :name="mdiChevronRight" /></q-item-section>
      </q-item>
    </q-list>
  </q-page>
</template>
