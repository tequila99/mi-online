<script setup lang="ts">
import { ref, watch } from 'vue'

import type { CVProfile } from '@/api/client'

const GRADES = ['junior', 'middle', 'senior', 'lead'] as const

const props = defineProps<{ profile: CVProfile | null; saving: boolean }>()
const open = defineModel<boolean>({ required: true })
const emit = defineEmits<{ save: [profile: CVProfile] }>()

const grade = ref<NonNullable<CVProfile['grade']> | null>(null)
const stack = ref<string[]>([])
const years = ref<number | null>(null)

watch(open, (isOpen) => {
  if (isOpen) {
    grade.value = props.profile?.grade ?? null
    stack.value = [...(props.profile?.stack ?? [])]
    years.value = props.profile?.years_experience ?? null
  }
})

function save(): void {
  emit('save', {
    // Parts the form does not edit are kept as the model produced them.
    projects: props.profile?.projects ?? [],
    summary: props.profile?.summary ?? '',
    grade: grade.value,
    stack: stack.value,
    years_experience: years.value,
  })
}
</script>

<template>
  <q-dialog v-model="open">
    <q-card style="width: 100%; max-width: 440px">
      <q-card-section>
        <div class="text-h6">Профиль из CV</div>
        <div class="text-body2 text-grey-7">
          Интервьюер опирается на эти данные. Поправьте, если разбор ошибся.
        </div>
      </q-card-section>
      <q-card-section class="q-gutter-md">
        <q-select v-model="grade" :options="[...GRADES]" label="Грейд" outlined clearable />
        <q-select
          v-model="stack"
          label="Стек"
          outlined
          multiple
          use-chips
          use-input
          new-value-mode="add-unique"
          hide-dropdown-icon
          hint="Введите технологию и нажмите Enter"
        />
        <q-input v-model.number="years" type="number" min="0" label="Лет опыта" outlined />
      </q-card-section>
      <q-card-actions align="right">
        <q-btn v-close-popup flat no-caps label="Отмена" />
        <q-btn color="primary" no-caps label="Сохранить" :loading="saving" @click="save" />
      </q-card-actions>
    </q-card>
  </q-dialog>
</template>
