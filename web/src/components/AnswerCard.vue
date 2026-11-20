<script setup lang="ts">
import { mdiLightbulbOutline, mdiPause, mdiPlay } from '@mdi/js'
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'

import HighlightedText from '@/components/HighlightedText.vue'
import { categoryLabel } from '@/features/report/highlight'
import type { Schemas } from '@/api/client'

const { t } = useI18n()

const props = defineProps<{ answer: Schemas['AnswerReview']; index: number; playing?: boolean; loading?: boolean }>()
const emit = defineEmits<{ playback: [] }>()

const issues = computed(() => props.answer.issues ?? [])
const missedPoints = computed(() => props.answer.missed_points ?? [])

const wording = computed(() => (props.answer.better_phrasing ?? '')
  .trim()
  .replace(/^in your place,?\s+i would say\s*[:：]\s*/i, ''))

const active = ref<number | null>(null)

function pick(i: number): void {
  active.value = active.value === i ? null : i
}
</script>

<template>
  <q-card flat bordered class="q-mb-md">
    <q-card-section>
      <div class="text-caption text-grey-7 q-mb-xs">{{ t('reports.answer', { index: index + 1 }) }}</div>
      <HighlightedText :text="answer.text" :issues="issues" :active="active" @pick="pick" />
    </q-card-section>

    <q-list v-if="issues.length" separator>
      <q-item
        v-for="(issue, i) in issues"
        :key="i"
        clickable
        :active="active === i"
        active-class="bg-blue-1"
        @click="pick(i)"
      >
        <q-item-section>
          <q-item-label overline>{{ categoryLabel(issue.category) }}</q-item-label>
          <q-item-label>
            <span class="text-strike text-grey-7">{{
              Array.from(answer.text).slice(issue.start, issue.end).join('')
            }}</span>
            → <span class="text-weight-medium">{{ issue.correction }}</span>
          </q-item-label>
          <q-item-label v-if="active === i" caption class="q-mt-xs" style="white-space: normal">
            {{ issue.explanation }}
          </q-item-label>
        </q-item-section>
      </q-item>
    </q-list>

    <q-card-section v-if="wording">
      <div class="suggested-wording">
        <div class="row items-center justify-between q-mb-xs">
          <div class="text-subtitle2">{{ t('reports.betterPhrasing') }}</div>
          <q-btn
            flat round dense class="wording-playback"
            :icon="playing ? mdiPause : mdiPlay"
            :loading="loading"
            :aria-label="t(playing ? 'reports.pauseWording' : 'reports.playWording')"
            @click="emit('playback')"
          />
        </div>
        {{ wording }}
      </div>
    </q-card-section>

    <q-card-section v-if="missedPoints.length">
      <div class="text-caption text-grey-7">{{ t('reports.missedPoints') }}</div>
      <q-list dense>
        <q-item v-for="(point, i) in missedPoints" :key="i" class="q-px-none">
          <q-item-section avatar style="min-width: 32px">
            <q-icon :name="mdiLightbulbOutline" color="warning" size="20px" />
          </q-item-section>
          <q-item-section>{{ point }}</q-item-section>
        </q-item>
      </q-list>
    </q-card-section>
  </q-card>
</template>


<style scoped>
.suggested-wording {
  --wording-playback-background: rgba(9, 91, 79, 0.12);
  background: #e9f3ee;
  color: var(--app-text);
  border-inline-start: 2px solid #9abdaf;
  border-radius: 8px;
  padding: 10px 12px;
  line-height: 1.5;
}
:global(body.body--dark .suggested-wording) {
  --wording-playback-background: rgba(229, 241, 233, 0.12);
  background: #22362d;
  border-inline-start-color: #507565;
}
.wording-playback {
  background: var(--wording-playback-background);
  min-width: 44px;
  min-height: 44px;
}
.suggested-wording .text-subtitle2,
.wording-playback {
  color: var(--app-accent-text);
}
</style>
