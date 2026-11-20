<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

const { t } = useI18n()

const props = defineProps<{ label: string; score: number; comment?: string }>()

const color = computed(() => (props.score >= 7 ? 'positive' : props.score >= 4 ? 'warning' : 'negative'))
</script>

<template>
  <div class="q-mb-md">
    <div class="row items-baseline justify-between">
      <span class="text-subtitle2">{{ label }}</span>
      <span class="text-weight-bold">{{ score }}<span class="text-grey-6">/10</span></span>
    </div>
    <q-linear-progress
      :value="score / 10"
      :color="color"
      rounded
      size="8px"
      class="q-my-xs"
      :aria-label="t('reports.score', { label, score })"
    />
    <div v-if="comment" class="text-body2 text-grey-7">{{ comment }}</div>
  </div>
</template>
