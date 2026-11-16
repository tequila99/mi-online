<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import { api } from '@/api/client'

const status = ref<'loading' | 'ok' | 'error'>('loading')
const version = ref<string>()
const label = computed(() => (version.value ? `${status.value} (v${version.value})` : status.value))

onMounted(async () => {
  const { data, error } = await api.GET('/api/health')
  if (error || !data) {
    status.value = 'error'
    return
  }
  status.value = 'ok'
  version.value = data.version
})
</script>

<template>
  <main>
    <h1>Mock Interviews</h1>
    <p data-testid="api-status">
      API: {{ label }}
    </p>
  </main>
</template>
