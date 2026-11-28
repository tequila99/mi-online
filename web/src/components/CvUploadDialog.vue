<script setup lang="ts">
import { mdiFilePdfBox } from '@mdi/js'
import { useQuasar } from 'quasar'
import { shallowRef } from 'vue'
import { useI18n } from 'vue-i18n'

import { api, type CVUploaded } from '@/api/client'
import { describeError } from '@/api/errors'

const { t } = useI18n()

const open = defineModel<boolean>({ required: true })
const emit = defineEmits<{ uploaded: [cv: CVUploaded] }>()
const quasar = useQuasar()
const title = shallowRef('')
const file = shallowRef<File | null>(null)
const busy = shallowRef(false)
const error = shallowRef('')

async function upload(): Promise<void> {
  if (!file.value || busy.value) return
  const body = new FormData()
  body.append('file', file.value)
  if (title.value.trim()) body.append('title', title.value.trim())
  busy.value = true
  error.value = ''
  try {
    const { data, error: failure } = await api.POST('/api/cv', {
      body: body as unknown as { file: string; title?: string },
      bodySerializer: (payload) => payload as unknown as FormData,
    })
    if (!data) {
      error.value = describeError(failure, t('resumes.uploadFailed'))
      return
    }
    open.value = false
    emit('uploaded', data)
  } catch {
    error.value = t('resumes.uploadRetry')
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <q-dialog
    v-model="open"
    :position="quasar.screen.lt.sm ? 'bottom' : 'standard'"
    :persistent="busy"
    aria-labelledby="cv-upload-title"
    @hide="title = ''; file = null; error = ''"
  >
    <q-card class="cv-upload">
      <q-form @submit="upload">
        <q-card-section>
          <h2 id="cv-upload-title" class="text-h6 q-my-none">{{ t('resumes.add') }}</h2>
        </q-card-section>
        <q-card-section class="app-form-stack q-pt-none">
          <q-file
            v-model="file"
            outlined
            clearable
            :disable="busy"
            :label="t('resumes.pdf')"
            accept=".pdf,application/pdf"
            @rejected="error = t('resumes.choosePdf')"
          >
            <template #prepend><q-icon :name="mdiFilePdfBox" /></template>
          </q-file>
          <q-input
            v-model="title"
            outlined
            :disable="busy"
            :label="t('resumes.title')"
            :hint="t('resumes.titleHint')"
            maxlength="255"
          />
          <p v-if="error" class="text-negative q-mb-none" role="alert">{{ error }}</p>
        </q-card-section>
        <q-card-actions align="right" class="app-bottom-actions app-stacked-actions">
          <q-btn unelevated no-caps class="app-action app-mobile-wide" type="submit" :label="t('common.upload')" :disable="!file" :loading="busy" />
          <q-btn flat no-caps :label="t('common.cancel')" :disable="busy" @click="open = false" />
        </q-card-actions>
      </q-form>
    </q-card>
  </q-dialog>
</template>

<style scoped>
.cv-upload {
  width: min(100%, 460px);
}
.q-dialog__inner--bottom .cv-upload {
  width: 100%;
  max-width: none;
  border-radius: 16px 16px 0 0;
  padding-bottom: env(safe-area-inset-bottom);
}
</style>
