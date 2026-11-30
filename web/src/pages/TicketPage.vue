<script setup lang="ts">
import { onMounted, shallowRef } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { useAuthStore } from '@/stores/auth'
import { useProfileStore } from '@/stores/profile'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const { t } = useI18n()
// Keep the secret only in this component's memory. Remove it before any requests.
let ticket = typeof route.query.t === 'string' ? route.query.t : ''
const name = shallowRef('')
const failed = shallowRef(false)
const busy = shallowRef(false)
const replacing = shallowRef(false)
async function post(action: 'peek' | 'redeem'): Promise<Response> {
  const response = await fetch(`/api/auth/ticket/${action}`, {
    method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ticket }),
  })
  if (!response.ok) throw new Error('Invalid link')
  return response
}
onMounted(async () => {
  await router.replace({ path: '/ticket', query: {} })
  if (!ticket) { failed.value = true; return }
  try {
    const body = await (await post('peek')).json() as { display_name: string | null }
    replacing.value = await auth.restore()
    name.value = body.display_name ?? t('handoff.telegramAccount')
  } catch { failed.value = true }
})
async function confirm(): Promise<void> {
  if (busy.value || failed.value || !name.value) return
  busy.value = true
  try {
    const body = await (await post('redeem')).json() as { return_to: string }
    ticket = ''
    useProfileStore().clear()
    await auth.signedIn()
    await router.replace(body.return_to)
  } catch { failed.value = true }
  finally { busy.value = false }
}
function cancel(): void { ticket = ''; void router.replace('/') }
</script>

<template>
  <main class="q-pa-lg text-center">
    <p v-if="failed" role="alert">{{ t('handoff.expired') }}</p>
    <template v-else-if="name">
      <h1 class="text-h5">{{ t('handoff.confirm', { name }) }}</h1>
      <p v-if="replacing">{{ t('handoff.replacing') }}</p>
      <q-btn color="primary" :loading="busy" :label="t('handoff.signIn')" @click="confirm" />
      <q-btn flat :disable="busy" :label="t('handoff.cancel')" @click="cancel" />
    </template>
    <q-spinner v-else />
  </main>
</template>
