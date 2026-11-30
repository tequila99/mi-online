<script setup lang="ts">
import { mdiDeleteOutline } from '@mdi/js'
import { shallowRef } from 'vue'
import { useRoute } from 'vue-router'
import { useI18n } from 'vue-i18n'

import ListAddButton from '@/components/ListAddButton.vue'
import ListSearch from '@/components/ListSearch.vue'

import InterviewHistoryRow from '@/components/InterviewHistoryRow.vue'
import InterviewSetupDialog from '@/components/InterviewSetupDialog.vue'
import { usePrimaryAction } from '@/composables/usePrimaryAction'
import { useInterviewDeletion } from '@/features/interviews/useInterviewDeletion'
import { useProfileStore } from '@/stores/profile'
import { resetTime } from '@/features/interviews/quota'
import { useInterviewHistory } from '@/features/interviews/useInterviewHistory'

const { t } = useI18n()
const profile = useProfileStore()

const route = useRoute()
const setupOpen = shallowRef(typeof route.query.cv === 'string')
const { inline } = usePrimaryAction(() => ({
  label: t('interviews.newAction'), enabled: profile.canCreate, onClick: () => { setupOpen.value = true },
}))

const { search, items, failed, loaded, scrollKey, load, retry, remove } = useInterviewHistory()
const { deleting, confirmDelete } = useInterviewDeletion(remove)
</script>

<template>
  <q-page class="app-page interviews-page">
    <ListSearch
      v-model="search" :placeholder="t('interviews.searchPlaceholder')"
      :label="t('interviews.search')"
    />

    <q-infinite-scroll :key="scrollKey" scroll-target="body" :offset="240" @load="load">
      <q-virtual-scroll
        v-if="items.length"
        scroll-target="body"
        :items="items"
        :virtual-scroll-item-size="92"
      >
        <template #default="{ item }">
          <q-slide-item
            :key="item.session_id"
            class="app-list-card q-mb-sm"
            right-color="negative"
            @right="({ reset }) => { reset(); confirmDelete(item) }"
          >
            <template #right>
              <q-icon :name="mdiDeleteOutline" aria-hidden="true" />
              <span class="q-ml-sm">{{ t('common.delete') }}</span>
            </template>
            <InterviewHistoryRow
              :interview="item" :deleting="deleting !== null"
              @delete="confirmDelete(item)"
            />
          </q-slide-item>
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

    <p v-if="profile.quota && !profile.canCreate" role="status">
      {{ t('quota.exhausted', { time: resetTime(profile.quota.resets_at) }) }}
    </p>
    <ListAddButton v-if="inline && profile.canCreate" :label="t('interviews.newAction')" @click="setupOpen = true" />

    <InterviewSetupDialog v-if="setupOpen" v-model="setupOpen" />
  </q-page>
</template>

<style scoped>
.interviews-page {
  padding-bottom: 84px;
}
.history-error {
  background: var(--app-surface);
  border-radius: 22px;
}
.history-empty {
  color: var(--app-muted);
  padding: 20px 8px;
  text-align: center;
}
</style>
