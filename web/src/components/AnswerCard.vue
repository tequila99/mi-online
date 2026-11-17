<script setup lang="ts">
import { mdiLightbulbOutline } from '@mdi/js'
import { computed, ref } from 'vue'

import HighlightedText from '@/components/HighlightedText.vue'
import { categoryLabel } from '@/features/report/highlight'
import type { Schemas } from '@/api/client'

const props = defineProps<{ answer: Schemas['AnswerReview']; index: number }>()

const issues = computed(() => props.answer.issues ?? [])
const missedPoints = computed(() => props.answer.missed_points ?? [])

const active = ref<number | null>(null)

function pick(i: number): void {
  active.value = active.value === i ? null : i
}
</script>

<template>
  <q-card flat bordered class="q-mb-md">
    <q-card-section>
      <div class="text-caption text-grey-7 q-mb-xs">Ответ {{ index + 1 }}</div>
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

    <q-card-section v-if="answer.better_phrasing" class="bg-grey-2 text-dark">
      <div class="text-caption text-grey-8">Как можно сказать</div>
      {{ answer.better_phrasing }}
    </q-card-section>

    <q-card-section v-if="missedPoints.length">
      <div class="text-caption text-grey-7">Что можно было добавить</div>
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
