<script setup lang="ts">
import { mdiClose } from '@mdi/js'
import { useQuasar } from 'quasar'
import { useI18n } from 'vue-i18n'

const open = defineModel<boolean>({ required: true })
defineProps<{ answer?: string | undefined; pending: boolean; message: string; nextReady: boolean }>()
defineEmits<{ next: []; retry: []; hide: [] }>()
const { t } = useI18n()
const $q = useQuasar()
</script>

<template>
  <q-dialog
v-model="open" :position="$q.screen.lt.sm ? 'bottom' : 'standard'"
    aria-labelledby="hint-title" @hide="$emit('hide')">
    <q-card class="hint-dialog">
      <q-card-section class="hint-header row items-center no-wrap justify-between">
        <h2 id="hint-title" class="text-h6 q-ma-none">{{ t('session.exampleAnswer') }}</h2>
        <q-btn
        v-close-popup flat round :icon="mdiClose"
          :aria-label="t('common.close')" />
      </q-card-section>
      <q-card-section aria-live="polite" class="hint-body q-pt-none">
        <p v-if="answer" class="q-mb-none hint-text">{{ answer }}</p>
        <q-spinner v-else-if="pending" size="36px" :aria-label="t('session.hintLoading')" />
        <p v-else class="hint-text q-mb-none">{{ message }}</p>
      </q-card-section>
      <q-card-actions class="hint-actions app-bottom-actions app-stacked-actions">
        <q-btn
unelevated rounded no-caps size="lg" class="app-action full-width app-mobile-wide"
          :label="t('session.nextHint')" :disable="!nextReady" @click="$emit('next')" />
        <q-btn v-if="!answer && !pending" flat no-caps :label="t('common.retry')" @click="$emit('retry')" />
      </q-card-actions>
    </q-card>
  </q-dialog>
</template>

<style scoped>
.hint-dialog {
  width: min(100%, 680px);
  height: min(65dvh, 600px);
  max-height: 85dvh;
  display: flex;
  flex-direction: column;
}
.q-dialog__inner--bottom .hint-dialog {
  width: 100%;
  max-width: none;
  border-radius: 20px 20px 0 0;
}
.hint-header {
  gap: 12px;
  padding: 20px clamp(24px, 6vw, 32px) 12px;
}
.hint-body {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 8px clamp(24px, 6vw, 32px) 24px;
}
.hint-text {
  font-size: clamp(22px, 5.5vw, 28px);
  line-height: 1.6;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.hint-actions {
  flex-shrink: 0;
  padding: 20px clamp(24px, 6vw, 32px);
  padding-bottom: max(20px, env(safe-area-inset-bottom));
  border-top: 1px solid var(--app-border);
}
@media (max-width: 599px) {
  .hint-actions { padding-inline: 24px; }
}
</style>
