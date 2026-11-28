<script setup lang="ts">
import { mdiPlus } from '@mdi/js'

defineProps<{ label: string }>()
defineEmits<{ click: [] }>()
</script>

<template>
  <q-page-sticky position="bottom-right" :offset="[0, 16]" class="list-add-button">
    <q-btn
      unelevated round :icon="mdiPlus" class="app-fab app-action"
      :aria-label="label" @click="$emit('click')"
    >
      <q-tooltip>{{ label }}</q-tooltip>
    </q-btn>
  </q-page-sticky>
</template>

<style scoped>
.list-add-button {
  /* Stay above list cards; QPageSticky accounts for the layout footer height. */
  z-index: 10;
  right: calc(
    max(0px, (100% - var(--app-page-max-width)) / 2)
    + max(var(--app-page-padding), env(safe-area-inset-right, 0px))
  );
}
</style>
