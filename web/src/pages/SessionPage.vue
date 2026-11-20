<script setup lang="ts">
import {
  mdiArrowLeft,
  mdiClose,
  mdiClosedCaption,
  mdiClosedCaptionOutline,
  mdiLightbulbOutline,
  mdiMicrophone,
  mdiMicrophoneOff,
  mdiPhoneHangup,
  mdiReplay,
  mdiSpeedometerSlow,
} from '@mdi/js'
import { useInterval, useQuasar } from 'quasar'
import { computed, onMounted, ref, useTemplateRef, watch } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'

import { api, type SessionSummary } from '@/api/client'
import { useLiveSession } from '@/composables/live-session'
import { useInterviewHint } from '@/features/session/useInterviewHint'
import { formatClock } from '@/shared/format'

const { t } = useI18n()

const props = defineProps<{ id: string }>()
const $q = useQuasar()
const router = useRouter()

const live = useLiveSession(() => props.id)
const session = ref<SessionSummary | null>(null)
const subtitles = ref(true)
const captionsBox = useTemplateRef<HTMLElement>('captionsBox')
const followCaptions = ref(true)

function trackCaptionScroll(): void {
  const box = captionsBox.value
  if (box) followCaptions.value = box.scrollHeight - box.clientHeight - box.scrollTop < 32
}

watch([live.captions, subtitles], () => {
  const box = captionsBox.value
  if (box && followCaptions.value) box.scrollTop = box.scrollHeight
}, { flush: 'post' })

onMounted(async () => {
  const { data } = await api.GET('/api/sessions/{session_id}', {
    params: { path: { session_id: props.id } },
  })
  session.value = data ?? null
})

const totalS = computed(() => (session.value?.config.duration_min ?? 15) * 60)
const remaining = computed(() => formatClock(totalS.value - live.elapsedS.value))

const status = computed(() => {
  switch (live.phase.value) {
    case 'idle':
      return t('session.ready')
    case 'connecting':
      return t('session.connecting')
    case 'reconnecting':
      return t('session.reconnecting')
    case 'dropped':
      return t('session.dropped')
    case 'ended':
      return t('interviews.completed')
    default:
      if (live.micPending.value) {
        return t('session.allowMic')
      }
      return live.agentSpeaking.value
        ? t('session.interviewerSpeaking')
        : live.userSpeaking.value
          ? t('session.canHearYou')
          : t('session.listening')
  }
})

const orbClass = computed(() => ({
  'orb--agent': live.phase.value === 'live' && live.agentSpeaking.value,
  'orb--user': live.phase.value === 'live' && live.userSpeaking.value,
  'orb--idle': live.phase.value !== 'live',
}))

const inCall = computed(() => ['live', 'reconnecting'].includes(live.phase.value))

const hintOpen = ref(false)
const displayedHint = ref<string>()
const hintsEnabled = computed(() => session.value?.config.mode === 'learning')
const canHint = computed(
  () => hintsEnabled.value && live.phase.value === 'live',
)
const hint = useInterviewHint(
  () => props.id,
  () => {
    const caption = live.captions.value.at(-1)
    return caption ? `${caption.id}:${caption.text}` : ''
  },
  () => canHint.value,
)

const latestHint = computed(() =>
  live.liveHint.value?.state === 'ready' ? live.liveHint.value.answer : hint.hint.value?.answer,
)
const nextHintReady = computed(() => Boolean(latestHint.value && latestHint.value !== displayedHint.value))
watch([hintOpen, latestHint], ([open, answer]) => {
  if (!open) displayedHint.value = undefined
  else if (!displayedHint.value && answer) displayedHint.value = answer
})

function showNextHint(): void {
  if (latestHint.value) displayedHint.value = latestHint.value
}

const hintPending = computed(() => live.liveHint.value?.state === 'pending' || hint.pending.value)
const hintMessage = computed(() => {
  if (hint.error.value) return t(hint.error.value)
  return t(live.liveHint.value?.state === 'unavailable' ? 'session.hintUnavailable' : 'session.hintWaiting')
})

watch(live.liveHint, hint.reset)


watch(live.endedByTimer, (ended) => {
  if (ended) goToReport()
})

const { registerInterval, removeInterval } = useInterval()
const checkCompletion = computed(() => {
  const phase = live.phase.value
  return phase === 'dropped' || (
    session.value !== null && live.elapsedS.value >= totalS.value && inCall.value
  )
})
let checking = false
async function refreshCompletion(): Promise<void> {
  if (!checkCompletion.value || checking) return
  checking = true
  try {
    const { data } = await api.GET('/api/sessions/{session_id}', {
      params: { path: { session_id: props.id } },
    })
    if (checkCompletion.value && (data?.status === 'completed' || data?.status === 'interrupted')) {
      removeInterval()
      goToReport()
    }
  } catch {
    // A temporary network failure should not interrupt the session or stop polling.
  } finally {
    checking = false
  }
}

watch(checkCompletion, (shouldCheck) => {
  if (shouldCheck) {
    void refreshCompletion()
    registerInterval(refreshCompletion, 2500)
  } else {
    removeInterval()
  }
})

async function ask(kind: 'repeat' | 'simplify'): Promise<void> {
  if (!(await live.request(kind))) {
    $q.notify({ type: 'warning', message: t('session.noResponse') })
  }
}

function confirmEnd(): void {
  $q.dialog({
    title: t('session.endQuestion'),
    message: t('session.endHint'),
    cancel: { label: t('session.continue'), flat: true, noCaps: true },
    ok: { label: t('session.end'), color: 'negative', noCaps: true },
  }).onOk(async () => {
    await live.end()
    await router.replace({ name: 'report', params: { id: props.id } })
  })
}

function goToReport(): void {
  void router.replace({ name: 'report', params: { id: props.id } })
}
</script>

<template>
  <q-layout view="hHh lpR fFf" class="session-layout bg-dark text-white">
    <q-page-container>
      <q-page class="q-pa-md session-page" :style-fn="() => ({ minHeight: '0' })">
        <div class="full-width row items-center justify-between">
          <q-btn
            v-if="!inCall"
            flat
            no-caps
            color="white"
            :label="t('session.back')"
            :icon="mdiArrowLeft"
            class="app-back"
            :to="{ name: 'interviews' }"
          />
          <span v-else />
          <div class="text-h6" aria-live="off">{{ remaining }}</div>
        </div>

        <div class="column items-center q-gutter-y-sm session-status">
          <div class="orb" :class="orbClass" aria-hidden="true" />
          <div class="text-h6" role="status">{{ status }}</div>
          <div v-if="live.error.value" class="text-negative text-center" role="alert">
            {{ live.error.value }}
          </div>
        </div>

        <div
          v-if="subtitles && inCall"
          ref="captionsBox"
          class="captions full-width"
          tabindex="0"
          :aria-label="t('session.captions')"
          aria-live="polite"
          @scroll.passive="trackCaptionScroll"
        >
          <div
            v-for="c in live.captions.value"
            :key="c.id"
            class="q-mb-xs"
            :class="{ 'text-italic': !c.final }"
          >
            {{ c.text }}
          </div>
        </div>
        <div v-else class="captions" />

        <q-dialog
          v-model="hintOpen"
          :position="$q.screen.lt.sm ? 'bottom' : 'standard'"
          aria-labelledby="hint-title"
          @hide="hint.reset"
        >
          <q-card class="hint-dialog">
            <q-card-section class="row items-center justify-between">
              <h2 id="hint-title" class="text-subtitle1 q-ma-none">{{ t('session.exampleAnswer') }}</h2>
              <q-btn v-close-popup flat round dense :icon="mdiClose" :aria-label="t('common.close')" />
            </q-card-section>
            <q-card-section aria-live="polite" class="q-pt-none">
              <p v-if="displayedHint" class="q-mb-none hint-text">{{ displayedHint }}</p>
              <q-spinner v-else-if="hintPending" :aria-label="t('session.hintLoading')" />
              <p v-else class="q-mb-none">{{ hintMessage }}</p>
            </q-card-section>
            <q-card-actions v-if="!hintPending && (nextHintReady || !displayedHint)" align="right">
              <q-btn v-if="nextHintReady" flat no-caps :label="t('session.nextHint')" @click="showNextHint" />
              <q-btn v-else flat no-caps :label="t('common.retry')" @click="hint.load" />
            </q-card-actions>
          </q-card>
        </q-dialog>

        <div class="column items-center q-gutter-y-sm full-width session-controls">
          <template v-if="live.phase.value === 'idle' || live.phase.value === 'dropped'">
            <q-btn
              size="lg"
              no-caps
              unelevated
              rounded
              class="q-px-xl app-action"
              :label="live.phase.value === 'dropped' ? t('session.rejoin') : t('session.join')"
              @click="live.connect"
            />
            <div class="text-caption text-grey-5 text-center">
              {{ t('session.equipment') }}
            </div>
          </template>

          <q-spinner v-else-if="live.phase.value === 'connecting'" size="32px" />

          <q-btn
            v-else-if="live.phase.value === 'ended'"
            class="app-action"
            size="lg"
            no-caps
            unelevated
            rounded
            :label="t('session.openReport')"
            @click="goToReport"
          />

          <template v-else>
            <div class="row q-gutter-md justify-center">
              <q-btn
                round
                size="lg"
                :color="live.micEnabled.value ? 'grey-9' : 'negative'"
                :icon="live.micEnabled.value ? mdiMicrophone : mdiMicrophoneOff"
                :aria-label="live.micEnabled.value ? t('session.micOff') : t('session.micOn')"
                @click="live.setMic(!live.micEnabled.value)"
              />
              <q-btn
                round
                size="lg"
                color="grey-9"
                :icon="subtitles ? mdiClosedCaption : mdiClosedCaptionOutline"
                :aria-label="t('session.captions')"
                @click="subtitles = !subtitles"
              />
              <q-btn
                round
                size="lg"
                color="negative"
                :icon="mdiPhoneHangup"
                :aria-label="t('session.endInterview')"
                @click="confirmEnd"
              />
            </div>
            <div class="row q-gutter-sm justify-center">
              <q-btn
                v-if="hintsEnabled"
                outline no-caps color="white"
                :icon="mdiLightbulbOutline" :label="t('session.hint')"
                :disable="!canHint"
                @click="hintOpen = true"
              />
              <q-btn
                outline
                no-caps
                color="white"
                :icon="mdiReplay"
                :label="t('session.repeat')"
                @click="ask('repeat')"
              />
              <q-btn
                outline
                no-caps
                color="white"
                :icon="mdiSpeedometerSlow"
                :label="t('session.simplify')"
                @click="ask('simplify')"
              />
            </div>
          </template>
        </div>
      </q-page>
    </q-page-container>
  </q-layout>
</template>

<style scoped lang="scss">
.session-page {
  max-width: 560px;
  margin: 0 auto;
  height: 100dvh;
  display: grid;
  grid-template-rows: auto auto minmax(0, 1fr) auto;
  gap: 12px;
  overflow: hidden;
  padding-bottom: max(16px, env(safe-area-inset-bottom));
}

.hint-dialog {
  width: min(100%, 680px);
  min-height: min(56dvh, 460px);
}
.q-dialog__inner--bottom .hint-dialog {
  width: 100%;
  max-width: none;
  min-height: 65dvh;
  border-radius: 16px 16px 0 0;
  padding-bottom: env(safe-area-inset-bottom);
}
.hint-text,
.captions {
  font-size: clamp(18px, 4.5vw, 22px);
  line-height: 1.5;
}
.hint-text {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.captions {
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  overflow-wrap: anywhere;
  max-width: 560px;
}

.orb {
  width: clamp(56px, 17dvh, 128px);
  aspect-ratio: 1;
  border-radius: 50%;
  background: radial-gradient(circle at 35% 30%, #8c9eff, #3f51b5 70%);
  transition:
    transform 0.25s ease,
    box-shadow 0.25s ease,
    opacity 0.25s ease;

  &--idle {
    opacity: 0.5;
  }

  &--agent {
    transform: scale(1.12);
    box-shadow: 0 0 48px 8px rgba(140, 158, 255, 0.55);
    animation: pulse 1.4s ease-in-out infinite;
  }

  &--user {
    background: radial-gradient(circle at 35% 30%, #80cbc4, #26a69a 70%);
    box-shadow: 0 0 40px 6px rgba(38, 166, 154, 0.5);
  }
}

@media (max-height: 500px) {
  .session-page {
    gap: 6px;
    padding-block: 8px;
  }
  .session-status {
    flex-direction: row;
    justify-content: center;
    column-gap: 12px;
  }
  .session-controls :deep(.q-btn) {
    font-size: 13px;
  }
}

@keyframes pulse {
  50% {
    transform: scale(1.2);
  }
}

@media (prefers-reduced-motion: reduce) {
  .orb--agent {
    animation: none;
  }
}
</style>
