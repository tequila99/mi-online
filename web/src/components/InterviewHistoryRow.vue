<script setup lang="ts">
import { mdiDeleteOutline, mdiStar, mdiStarHalfFull, mdiStarOutline } from '@mdi/js'
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

import type { InterviewHistoryItem } from '@/features/interviews/useInterviewHistory'
import { formatDateTime } from '@/shared/format'

const { t, n } = useI18n()

const props = defineProps<{ interview: InterviewHistoryItem; deleting?: boolean }>()
const emit = defineEmits<{ delete: [] }>()
const topics = computed(() => props.interview.config.scope.join(', '))
const interrupted = computed(() => props.interview.status === 'interrupted')
const date = computed(() => props.interview.started_at ?? props.interview.created_at)
const duration = computed(() => {
  const { started_at, ended_at, config } = props.interview
  if (!started_at || !ended_at) return t('interviews.planned', { count: config.duration_min })
  const seconds = Math.max(0, Math.round((Date.parse(ended_at) - Date.parse(started_at)) / 1000))
  return seconds < 60 ? t('interviews.seconds', { count: seconds }) : t('interviews.minutes', { count: Math.round(seconds / 60) })
})
const grade = computed(() => {
  const { tech_level } = props.interview.config
  return tech_level.charAt(0).toUpperCase() + tech_level.slice(1)
})
const ratingLabel = computed(() => {
  if (props.interview.rating != null) return t('interviews.rating', { score: n(props.interview.rating) })
  if (props.interview.report_status === 'pending' || props.interview.report_status === 'running') {
    return t('interviews.ratingPending')
  }
  return t('interviews.unrated')
})
</script>

<template>
  <div class="history-row">
    <q-item
      clickable
      class="history-item"
      draggable="false"
      :to="{ name: 'report', params: { id: interview.session_id } }"
    >
      <q-item-section avatar class="history-icon">
        <q-avatar
          size="40px"
          class="app-list-avatar"
          :class="{ interrupted }"
          font-size="15px"
          :aria-label="interview.assessed_cefr ? t('interviews.assessedLevel') : t('interviews.selectedLevel')"
        >
          {{ interview.assessed_cefr ?? interview.config.language_level }}
          <q-tooltip>{{ interview.assessed_cefr ? t('interviews.assessedLevel') : t('interviews.selectedLevel') }}</q-tooltip>
        </q-avatar>
      </q-item-section>

      <div class="history-content">
        <q-item-label class="history-title app-list-title" :title="interview.config.title ?? topics">
          {{ interview.config.title ?? topics }}
        </q-item-label>
        <div class="history-context">
          <span class="history-topics">{{ interview.config.title ? topics : '' }}</span>
          <time :datetime="date">{{ formatDateTime(date) }}</time>
        </div>
        <div class="history-bottom">
          <span class="history-duration" :title="interrupted ? t('interviews.interrupted') : t('interviews.completed')">
            {{ duration }}
          </span>
          <q-chip dense class="history-grade" :title="t('interviews.selectedSeniority')">{{ grade }}</q-chip>
          <span class="history-rating" role="img" :aria-label="ratingLabel" :title="ratingLabel">
            <q-rating
              :model-value="interview.rating ?? 0" :max="5" readonly
              :icon="mdiStarOutline" :icon-selected="mdiStar" :icon-half="mdiStarHalfFull"
              size="15px" aria-hidden="true"
            />
          </span>
        </div>
      </div>
    </q-item>
    <q-btn
      flat round dense :icon="mdiDeleteOutline" class="resume-delete"
      :aria-label="t('interviews.deleteNamed', { name: interview.config.title ?? topics })"
      :disable="deleting" @click="emit('delete')"
    >
      <q-tooltip>{{ t('common.delete') }}</q-tooltip>
    </q-btn>
  </div>
</template>

<style scoped>
.history-row {
  display: flex;
  align-items: center;
  padding-right: 12px;
  background: var(--app-surface);
}
.history-item {
  flex: 1;
  min-width: 0;
  min-height: 76px;
  align-items: center;
  padding: 12px;
}
.history-icon {
  min-width: auto;
  padding-right: 12px;
}
.history-icon .interrupted {
  color: var(--app-muted);
  background: var(--app-bg);
}
.history-content {
  flex: 1;
  min-width: 0;
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 5px;
}
.history-title,
.history-topics {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.history-context,
.history-bottom {
  display: flex;
  align-items: center;
  gap: 7px;
}
.history-topics {
  flex: 1;
  min-width: 0;
  color: var(--app-muted);
  font-size: 13px;
}
time,
.history-duration {
  white-space: nowrap;
  color: var(--app-muted);
  font-size: 12px;
}
.history-grade {
  margin: 0;
  background: var(--app-tint);
  color: var(--app-accent-text);
  font-size: 11px;
}
.history-rating {
  margin-inline-start: auto;
  flex-shrink: 0;
  color: var(--app-section-title);
}
.history-rating :deep(.q-rating) {
  color: inherit;
}
@media (max-width: 420px) {
  .history-item {
    padding-inline: 9px;
  }
  .history-icon {
    padding-right: 8px;
  }
  time {
    font-size: 11px;
  }
}
</style>
