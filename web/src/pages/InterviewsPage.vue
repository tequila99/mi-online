<script setup lang="ts">
import { mdiMagnify, mdiPlus } from '@mdi/js'
import { shallowRef } from 'vue'
import { useRoute } from 'vue-router'
import { useI18n } from 'vue-i18n'

import InterviewHistoryRow from '@/components/InterviewHistoryRow.vue'
import InterviewSetupDialog from '@/components/InterviewSetupDialog.vue'
import { useInterviewHistory } from '@/features/interviews/useInterviewHistory'

const { t } = useI18n()

const route = useRoute()
const setupOpen = shallowRef(typeof route.query.cv === 'string')
const { search, items, failed, loaded, scrollKey, load, retry } = useInterviewHistory()
</script>

<template>
  <q-page class="app-page interviews-page">
    <q-input
      v-model="search"
      rounded outlined dense clearable
      :debounce="300"
      maxlength="120"
      :placeholder="t('interviews.searchPlaceholder')"
      :aria-label="t('interviews.search')"
      class="history-search q-mb-md"
    >
      <template #prepend><q-icon :name="mdiMagnify" /></template>
    </q-input>

    <q-infinite-scroll :key="scrollKey" scroll-target="body" :offset="240" @load="load">
      <q-virtual-scroll
        v-if="items.length"
        scroll-target="body"
        :items="items"
        :virtual-scroll-item-size="92"
      >
        <template #default="{ item }">
          <InterviewHistoryRow :key="item.session_id" :interview="item" />
        </template>
      </q-virtual-scroll>

      <p v-else-if="loaded && !failed" class="history-empty">
        {{ search?.trim() ? t('interviews.noMatches') : t('interviews.empty') }}
      </p>

      <template #loading>
        <div class="row justify-center q-pa-md" role="status" :aria-label="t('interviews.loading')">
          <q-spinner color="primary" size="28px" />
        </div>
      </template>
    </q-infinite-scroll>

    <q-banner v-if="failed" rounded class="history-error" role="alert">
      {{ t('interviews.loadFailed') }}
      <template #action><q-btn flat no-caps :label="t('common.retry')" @click="retry" /></template>
    </q-banner>

    <q-page-sticky position="bottom-right" :offset="[20, 16]">
      <q-btn
        unelevated round :icon="mdiPlus" class="app-fab app-action"
        :aria-label="t('interviews.newAction')" @click="setupOpen = true"
      />
    </q-page-sticky>

    <InterviewSetupDialog v-if="setupOpen" v-model="setupOpen" />
  </q-page>
</template>

<style scoped>
.interviews-page {
  padding-bottom: 84px;
}
.history-search, .history-error {
  background: var(--app-surface);
  border-radius: 22px;
}
.history-empty {
  color: var(--app-muted);
  padding: 20px 8px;
  text-align: center;
}
</style>
