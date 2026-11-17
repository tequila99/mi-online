import { LocalStorage } from 'quasar'
import { defineStore } from 'pinia'
import { computed, ref } from 'vue'

const STORAGE_KEY = 'mockint.apiKey'

/** The owner's API key (MVP protection, plan S3), kept in the browser's local storage. */
export const useAuthStore = defineStore('auth', () => {
  const apiKey = ref<string>(LocalStorage.getItem<string>(STORAGE_KEY) ?? '')
  const rejected = ref(false)

  const hasKey = computed(() => apiKey.value.length > 0)

  function setKey(key: string): void {
    apiKey.value = key.trim()
    rejected.value = false
    if (apiKey.value) {
      LocalStorage.set(STORAGE_KEY, apiKey.value)
    } else {
      LocalStorage.remove(STORAGE_KEY)
    }
  }

  function markRejected(): void {
    rejected.value = true
  }

  return { apiKey, rejected, hasKey, setKey, markRejected }
})
