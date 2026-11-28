<script setup lang="ts">
import { mdiMagnify } from '@mdi/js'

const search = defineModel<string | null>()
defineProps<{ label: string; placeholder: string }>()
</script>

<template>
  <div class="list-search">
    <q-input
      v-model="search" rounded outlined dense clearable :debounce="300" maxlength="120"
      :placeholder="placeholder" :aria-label="label" class="list-search-input"
    >
      <template #prepend><q-icon :name="mdiMagnify" /></template>
    </q-input>
  </div>
</template>

<style scoped>
.list-search {
  position: sticky;
  top: var(--app-header-height);
  z-index: 20;
  background: var(--app-bg);
  padding-block: 16px;
  margin-top: -16px;
}
.list-search-input {
  background: var(--app-surface);
  border-radius: 22px;
}
</style>
