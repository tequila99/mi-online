<script setup lang="ts" generic="Value extends string">
import { mdiCheck, mdiChevronDown } from '@mdi/js'
import { computed, shallowRef } from 'vue'

const props = defineProps<{
  disabled?: boolean
  label: string
  options: { label: string; value: Value }[]
}>()
const value = defineModel<Value>({ required: true })
const open = shallowRef(false)
const selectedLabel = computed(() => props.options.find((option) => option.value === value.value)?.label)

function choose(option: Value): void {
  value.value = option
  open.value = false
}
</script>

<template>
  <template v-if="$q.screen.lt.sm || $q.platform.is.mobile">
    <q-btn
      :disable="disabled"
      outline no-caps class="settings-trigger"
      aria-haspopup="dialog" :aria-expanded="open"
      @click="open = true"
    >
      <span class="column items-start">
        <span class="text-caption">{{ label }}</span>
        <span>{{ selectedLabel }}</span>
      </span>
      <q-icon :name="mdiChevronDown" aria-hidden="true" />
    </q-btn>
    <q-dialog v-model="open" position="bottom" :aria-label="label">
      <q-card flat bordered class="settings-sheet">
        <q-card-section class="text-h6">{{ label }}</q-card-section>
        <q-list>
          <q-item
            v-for="option in options" :key="option.value"
            tag="button" type="button" class="settings-option full-width text-left"
            clickable :disable="disabled" :active="option.value === value" :aria-pressed="option.value === value"
            @click="choose(option.value)"
          >
            <q-item-section>{{ option.label }}</q-item-section>
            <q-item-section v-if="option.value === value" side>
              <q-icon :name="mdiCheck" color="primary" />
            </q-item-section>
          </q-item>
        </q-list>
      </q-card>
    </q-dialog>
  </template>
  <q-select v-else v-model="value" :disable="disabled" behavior="menu" outlined emit-value map-options :options="options" :label="label" />
</template>

<style scoped>
.settings-trigger {
  width: 100%;
  min-height: 56px;
}
.settings-trigger :deep(.q-btn__content) {
  justify-content: space-between;
}
.settings-sheet {
  width: 100%;
  border-radius: 16px 16px 0 0;
  padding-bottom: calc(8px + env(safe-area-inset-bottom));
}
.settings-option {
  border: 0;
  background: transparent;
  font: inherit;
}
.settings-option.q-item--active {
  background: var(--app-tint);
  color: var(--app-accent-text);
}
</style>
