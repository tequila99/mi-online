<script setup lang="ts">
import { mdiContentCopy } from '@mdi/js'
import { useQuasar } from 'quasar'
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'

import { api, type Schemas } from '@/api/client'
import { platform } from '@/platform'
import { snippets } from './snippets'

defineProps<{ url: string }>()

const { t } = useI18n()
const $q = useQuasar()
const tokens = ref<Schemas['TokenMetadata'][]>([])
const issued = ref<Schemas['TokenIssued'] | null>(null)
const creating = ref(false)
const busy = ref(false)
const error = ref('')
const warning = ref('')
const copied = ref(false)
const name = ref('')
const ttl = ref<30 | 90 | 365>(90)
const sendToBot = ref(true)
const selectedClient = ref('Claude Code')
const configs = computed(() => issued.value ? snippets(issued.value.mcp_url) : {})
const activeSnippet = computed(() => configs.value[selectedClient.value] ?? '')

async function load(): Promise<void> {
  try {
    const { data } = await api.GET('/api/tokens')
    if (!data) throw new Error()
    tokens.value = data
  } catch {
    error.value = t('agents.loadFailed')
  }
}

function openCreate(): void {
  name.value = ''
  ttl.value = 90
  sendToBot.value = true
  warning.value = ''
  error.value = ''
  creating.value = true
}

async function create(): Promise<void> {
  if (busy.value || !name.value.trim()) return
  busy.value = true
  error.value = ''
  try {
    if (platform.kind === 'telegram' && sendToBot.value && !await platform.requestWriteAccess()) {
      sendToBot.value = false
      warning.value = t('agents.writeDenied')
    }
    const { data, response } = await api.POST('/api/tokens', {
      body: { name: name.value.trim(), ttl_days: ttl.value,
        send_to_telegram: platform.kind === 'telegram' && sendToBot.value },
    })
    if (!data) {
      error.value = t(response.status === 409 ? 'agents.limit' : 'agents.createFailed')
      return
    }
    creating.value = false
    selectedClient.value = 'Claude Code'
    issued.value = data
    await load()
  } catch {
    error.value = t('agents.createFailed')
  } finally {
    busy.value = false
  }
}

async function revoke(id: string): Promise<void> {
  if (busy.value) return
  // Telegram Mini App webviews may block window.confirm; Quasar renders its own dialog.
  const confirmed = await new Promise<boolean>((resolve) => {
    $q.dialog({
      title: t('agents.revoke'),
      message: t('agents.confirmRevoke'),
      cancel: true,
      persistent: true,
    }).onOk(() => resolve(true)).onCancel(() => resolve(false))
  })
  if (!confirmed) return
  busy.value = true
  error.value = ''
  try {
    const { response } = await api.DELETE('/api/tokens/{token_id}', { params: { path: { token_id: id } } })
    if (!response.ok) throw new Error()
    tokens.value = tokens.value.filter((token) => token.id !== id)
  } catch {
    error.value = t('agents.revokeFailed')
  } finally {
    busy.value = false
  }
}

async function copy(value: string): Promise<void> {
  try {
    await navigator.clipboard.writeText(value)
    copied.value = true
  } catch {
    copied.value = false
    warning.value = t('agents.copyFailed')
  }
}

function dismissToken(): void {
  issued.value = null
  copied.value = false
  warning.value = ''
}

onMounted(load)
</script>

<template>
  <q-card flat bordered>
    <q-card-section>
      <h2 class="text-h6 q-my-none">{{ t('agents.title') }}</h2>
      <p class="q-mt-sm"><code>{{ url }}</code></p>
      <q-list v-if="tokens.length" separator>
        <q-item v-for="token in tokens" :key="token.id" class="q-px-none">
          <q-item-section>
            <q-item-label>{{ token.name }}</q-item-label>
            <q-item-label caption>
              {{ token.display_prefix }} · {{ t('agents.expires') }} {{ new Date(token.expires_at).toLocaleDateString() }}
            </q-item-label>
          </q-item-section>
          <q-item-section side>
            <q-btn flat color="negative" :label="t('agents.revoke')" :disable="busy" @click="revoke(token.id)" />
          </q-item-section>
        </q-item>
      </q-list>
      <p v-if="error && !creating" role="alert" class="text-negative">{{ error }}</p>
      <q-btn class="q-mt-sm" color="primary" :label="t('agents.create')" @click="openCreate" />
    </q-card-section>
  </q-card>
  <q-dialog v-model="creating" :persistent="busy">
    <q-card class="agent-dialog">
      <q-form @submit="create">
        <q-card-section class="q-gutter-md">
          <div class="text-h6">{{ t('agents.create') }}</div>
          <q-input v-model="name" outlined :label="t('agents.name')" maxlength="64" required />
          <q-select v-model="ttl" outlined :label="t('agents.ttl')" :options="[30, 90, 365]" />
          <q-checkbox v-if="platform.kind === 'telegram'" v-model="sendToBot" :label="t('agents.send')" />
          <p v-if="warning" role="status">{{ warning }}</p>
          <p v-if="error" role="alert" class="text-negative">{{ error }}</p>
        </q-card-section>
        <q-card-actions align="right">
          <q-btn v-close-popup flat :disable="busy" :label="t('agents.cancel')" />
          <q-btn type="submit" color="primary" :loading="busy" :label="t('agents.create')" />
        </q-card-actions>
      </q-form>
    </q-card>
  </q-dialog>
  <q-dialog :model-value="issued !== null" @update:model-value="(open) => { if (!open) dismissToken() }">
    <q-card v-if="issued" class="agent-dialog">
      <q-card-section>
        <div class="text-h6">{{ t('agents.created') }}</div>
        <p>{{ t('agents.secret') }}</p>
        <q-input :model-value="issued.token" readonly outlined :label="t('agents.token')">
          <template #append>
            <q-btn flat round :icon="mdiContentCopy" :aria-label="t('agents.copy')" @click="copy(issued.token)" />
          </template>
        </q-input>
        <p v-if="issued.telegram" role="status">
          {{ t(issued.telegram.sent ? 'agents.sent' : 'agents.' + (issued.telegram.error ?? 'bot_unavailable')) }}
        </p>
        <p>{{ t(selectedClient === 'pi' ? 'agents.configurePi' : 'agents.configure') }}</p>
        <p v-if="selectedClient === 'pi'">pi-mcp-extension · <code>~/.pi/agent/mcp.json</code></p>
        <q-tabs v-model="selectedClient" align="left" dense>
          <q-tab v-for="client in Object.keys(configs)" :key="client" :name="client" :label="client" />
        </q-tabs>
        <div class="agent-snippet-block">
          <pre class="agent-snippet">{{ activeSnippet }}</pre>
          <q-btn flat round :icon="mdiContentCopy" :aria-label="t('agents.copyConfig')" @click="copy(activeSnippet)" />
        </div>
        <p v-if="copied" role="status">{{ t('agents.copied') }}</p>
        <p v-if="warning" role="status">{{ warning }}</p>
      </q-card-section>
      <q-card-actions align="right">
        <q-btn v-close-popup flat :label="t('agents.close')" />
      </q-card-actions>
    </q-card>
  </q-dialog>
</template>

<style scoped>
.agent-dialog { width: min(100%, 560px); }
.agent-snippet-block {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  align-items: start;
  gap: 8px;
  margin-top: 12px;
}
.agent-snippet { margin: 0; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; }
</style>
