<script setup lang="ts">
import { ref, watch } from 'vue'

import { useAuthStore } from '@/stores/auth'

const open = defineModel<boolean>({ required: true })
const auth = useAuthStore()
const draft = ref(auth.apiKey)

watch(open, (isOpen) => {
  if (isOpen) {
    draft.value = auth.apiKey
  }
})

function save(): void {
  auth.setKey(draft.value)
  open.value = false
}
</script>

<template>
  <q-dialog v-model="open">
    <q-card style="min-width: 300px; max-width: 420px; width: 100%">
      <q-card-section>
        <div class="text-h6">Ключ доступа</div>
        <div class="text-body2 text-grey-7 q-mt-xs">
          Значение API_KEY из настроек сервера. Хранится только в этом браузере.
        </div>
      </q-card-section>
      <q-card-section class="q-pt-none">
        <q-input
          v-model="draft"
          type="password"
          label="API-ключ"
          autocomplete="off"
          autofocus
          outlined
          @keyup.enter="save"
        />
      </q-card-section>
      <q-card-actions align="right">
        <q-btn v-close-popup flat label="Отмена" />
        <q-btn color="primary" label="Сохранить" @click="save" />
      </q-card-actions>
    </q-card>
  </q-dialog>
</template>
