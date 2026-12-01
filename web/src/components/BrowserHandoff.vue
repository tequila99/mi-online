<script setup lang="ts">
import { useI18n } from 'vue-i18n'
import { useTicketLink } from '@/features/session/useTicketLink'
const props = defineProps<{ returnTo: string; message?: string }>()
const { t } = useI18n()
const { ready, failed, open, retry } = useTicketLink(() => props.returnTo)
</script>

<template>
  <div class="text-center q-gutter-sm" role="status">
    <p v-if="message">{{ message }}</p>
    <q-btn v-if="failed && !ready" flat :label="t('handoff.retry')" @click="retry" />
    <q-btn outline :disable="!ready" :loading="!ready && !failed" :label="t('handoff.open')" @click="open" />
  </div>
</template>
