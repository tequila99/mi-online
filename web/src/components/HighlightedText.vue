<script setup lang="ts">
import { computed } from 'vue'

import { segmentText } from '@/features/report/highlight'

interface Issue {
  start: number
  end: number
  category: string
}

const props = defineProps<{ text: string; issues: readonly Issue[]; active?: number | null }>()
const emit = defineEmits<{ pick: [index: number] }>()

const segments = computed(() => segmentText(props.text, props.issues))

function categoryOf(issueIndexes: number[]): string {
  const first = issueIndexes[0]
  return first === undefined ? '' : (props.issues[first]?.category ?? '')
}
</script>

<template>
  <p class="highlighted-text q-mb-none">
    <template v-for="(segment, i) in segments" :key="i">
      <span
        v-if="segment.issues.length"
        :class="[
          'issue-mark',
          `issue-mark--${categoryOf(segment.issues)}`,
          { 'text-weight-bold': segment.issues.includes(active ?? -1) },
        ]"
        role="button"
        tabindex="0"
        @click="emit('pick', segment.issues[0]!)"
        @keyup.enter="emit('pick', segment.issues[0]!)"
        >{{ segment.text }}</span
      >
      <template v-else>{{ segment.text }}</template>
    </template>
  </p>
</template>
