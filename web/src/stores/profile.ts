import { defineStore } from 'pinia'
import { computed, onScopeDispose, shallowRef, watch } from 'vue'

import { DURATION_STEP_MIN } from '@/features/interviews/quota'

import { api, type Schemas } from '@/api/client'
import { i18n, type AppLocale } from '@/i18n'

export const useProfileStore = defineStore('profile', () => {
  const profile = shallowRef<Schemas['MeResponse'] | null>(null)
  const failed = shallowRef(false)
  let generation = 0
  let sessionVersion = 0
  const savingLanguage = shallowRef(false)
  let timer: ReturnType<typeof setTimeout> | undefined
  const quota = computed(() => profile.value?.quota ?? null)
  const unlimited = computed(() => profile.value?.unlimited ?? false)
  const language = computed(() => profile.value?.language ?? null)
  const allowedMax = computed(() => unlimited.value ? 60 : quota.value?.allowed_max_min ?? 0)
  const canCreate = computed(() => allowedMax.value >= DURATION_STEP_MIN)

  function apply(data: Schemas['MeResponse']): void {
    profile.value = data
    if (data.language) i18n.global.locale.value = data.language === 'ru' ? 'ru-RU' : 'en-US'
  }

  async function load(): Promise<void> {
    if (savingLanguage.value) return
    const current = ++generation
    try {
      const { data } = await api.GET('/api/me')
      if (!data) throw new Error('Profile unavailable')
      if (current === generation) {
        failed.value = false
        apply(data)
      }
    } catch (error) {
      if (current === generation) failed.value = true
      throw error
    }
  }

  // Refreshes after mutations must not turn a successful operation into an error.
  async function refresh(): Promise<void> {
    try { await load() } catch { /* The next navigation retries the profile request. */ }
  }

  async function setLanguage(locale: AppLocale): Promise<void> {
    if (savingLanguage.value) return
    const session = sessionVersion
    ++generation // A GET started before this mutation must not overwrite its result.
    savingLanguage.value = true
    try {
      const { data } = await api.PATCH('/api/me', { body: { language: locale === 'ru-RU' ? 'ru' : 'en' } })
      if (session !== sessionVersion) return
      if (!data) throw new Error('Could not save language')
      failed.value = false
      apply(data)
    } finally {
      if (session === sessionVersion) savingLanguage.value = false
    }
  }

  function scheduleReset(): void {
    clearTimeout(timer)
    if (!quota.value) return
    const delay = Math.max(1000, new Date(quota.value.resets_at).getTime() - Date.now() + 100)
    timer = setTimeout(async () => {
      await refresh()
      scheduleReset()
    }, failed.value ? 60000 : Math.min(delay, 2147483647))
  }
  watch(quota, scheduleReset)
  function onFocus(): void { if (profile.value) void refresh() }
  window.addEventListener('focus', onFocus)
  onScopeDispose(() => {
    clearTimeout(timer)
    window.removeEventListener('focus', onFocus)
  })

  function clear(): void {
    ++sessionVersion
    savingLanguage.value = false
    ++generation
    profile.value = null
    failed.value = false
    clearTimeout(timer)
  }

  return { savingLanguage, failed, profile, quota, unlimited, language, allowedMax, canCreate, load, refresh, setLanguage, clear }
})
