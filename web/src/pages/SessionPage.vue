<script setup lang="ts">
import {
  mdiArrowLeft,
  mdiClosedCaption,
  mdiClosedCaptionOutline,
  mdiLightbulbOutline,
  mdiMicrophone,
  mdiMicrophoneOff,
  mdiPhoneHangup,
  mdiReplay,
  mdiVolumeHigh,
  mdiVolumeOff,
} from '@mdi/js'
import { useInterval, useQuasar } from 'quasar'
import { computed, inject, onMounted, onScopeDispose, ref, shallowRef, useTemplateRef, watch } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'

import { api, type SessionSummary } from '@/api/client'
import BrowserHandoff from '@/components/BrowserHandoff.vue'
import SpeechActivity from '@/components/SpeechActivity.vue'
import InterviewHintPanel from '@/components/InterviewHintPanel.vue'
import { useLiveSession } from '@/composables/live-session'
import { usePlatform } from '@/composables/platform'
import { sessionBackKey } from '@/composables/useBackButton'
import { useInterviewHint } from '@/features/session/useInterviewHint'
import { useScreenWakeLock } from '@/features/session/wakeLock'
import { useProfileStore } from '@/stores/profile'
import { formatClock } from '@/shared/format'

const { t } = useI18n()
const platform = usePlatform()
const inlineBack = !platform.backButton.available
const sessionBack = inject(sessionBackKey)
const props = defineProps<{ id: string }>()
const $q = useQuasar()
const router = useRouter()

const volumeExpanded = ref(false)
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

const speaker = computed(() => live.phase.value !== 'live' ? 'idle'
  : Math.max(...live.agentBands.value) > 0.05 || live.agentSpeaking.value ? 'agent'
    : live.micEnabled.value && (Math.max(...live.userBands.value) > 0.05 || live.userSpeaking.value) ? 'user' : 'idle')
const inCall = computed(() => ['live', 'reconnecting'].includes(live.phase.value))
const guardActive = computed(() => inCall.value || live.phase.value === 'connecting')
// A dropped candidate is coming back without a gesture, so the screen stays awake meanwhile.
const wake = useScreenWakeLock(() => guardActive.value || live.phase.value === 'dropped')
// Gesture handlers: the wake-lock video has to be primed before anything is awaited.
function join(): void {
  wake.prime()
  void live.connect().then(() => {
    if (!guardActive.value && live.phase.value !== 'dropped') wake.release()
  })
}
function unlock(): void {
  wake.prime()
  void live.unlockAudio()
}
let endDialog: ReturnType<typeof $q.dialog> | undefined
let ending = false
// Native Back must not leave a starting or running interview: it either asks to end it or waits.
if (sessionBack) {
  sessionBack.value = () => {
    if (inCall.value) confirmEnd()
    return guardActive.value || ending
  }
}
watch(guardActive, (active, _, onCleanup) => {
  if (!active) return
  platform.guardClosing(true)
  onCleanup(() => platform.guardClosing(false))
})
onScopeDispose(() => {
  endDialog?.hide()
  if (sessionBack) sessionBack.value = undefined
})
const startupExpired = shallowRef(false)
const waitingForGreeting = computed(() =>
  !startupExpired.value && !live.error.value && !live.fallback.value && !live.needsAudioUnlock.value && !live.hasAgentSpoken.value &&
  ['connecting', 'live', 'reconnecting'].includes(live.phase.value),
)
const handoffMessage = computed(() => {
  const reason = live.fallback.value
  if (!reason) return t('handoff.ios')
  return reason === 'device-error' ? t('handoff.voiceUnavailable') : t(`handoff.reason.${reason}`)
})
let startupTimer: ReturnType<typeof setTimeout> | undefined
watch(waitingForGreeting, (waiting) => {
  clearTimeout(startupTimer)
  if (waiting) startupTimer = setTimeout(() => { startupExpired.value = true }, 45000)
})
watch(live.phase, (phase) => { if (phase === 'connecting') startupExpired.value = false })
onScopeDispose(() => clearTimeout(startupTimer))

const hintOpen = ref(false)
const displayedHint = ref<string>()
const hintsEnabled = computed(() => session.value?.config.mode === 'learning')
const canHint = computed(
  () => hintsEnabled.value && live.phase.value === 'live' && !waitingForGreeting.value,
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
// The interview was closed while the candidate was away (reconnect window, timer).
watch(live.closedWhileAway, (closed) => {
  if (closed) goToReport()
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

async function ask(kind: 'repeat'): Promise<void> {
  if (!(await live.request(kind))) {
    $q.notify({ type: 'warning', message: t('session.noResponse') })
  }
}

function confirmEnd(): void {
  if (endDialog || ending) return
  endDialog = $q.dialog({
    title: t('session.endQuestion'),
    message: t('session.endHint'),
    cancel: { label: t('session.continue'), flat: true, noCaps: true },
    ok: { label: t('session.end'), color: 'negative', noCaps: true },
  }).onOk(async () => {
    ending = true
    try {
      await live.end()
      await router.replace({ name: 'report', params: { id: props.id } })
    } finally {
      ending = false
    }
  }).onDismiss(() => { endDialog = undefined })
}

function goToReport(): void {
  void useProfileStore().refresh()
  void router.replace({ name: 'report', params: { id: props.id } })
}
</script>

<template>
  <q-layout view="hHh lpR fFf" class="session-layout bg-dark text-white" :class="{ 'telegram-session': platform.kind === 'telegram' }">
    <q-page-container :inert="waitingForGreeting ? true : undefined" :aria-busy="waitingForGreeting">
      <q-page class="q-pa-md session-page" :style-fn="() => ({ minHeight: '0' })">
        <div class="full-width row items-center justify-between">
          <q-btn
            v-if="!inCall && inlineBack"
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
          <SpeechActivity :speaker="speaker" :levels="speaker === 'agent' ? live.agentBands.value : speaker === 'user' ? live.userBands.value : []" />
          <div class="text-h6" :class="{ 'sr-only': live.phase.value === 'live' && !live.micPending.value }" role="status">{{ status }}</div>
          <div v-if="startupExpired && !live.hasAgentSpoken.value" class="text-warning text-center" role="alert">
            {{ t('session.greetingTimeout') }}
          </div>
          <BrowserHandoff
            v-if="platform.kind === 'telegram' && (live.fallback.value || (platform.isIOS && live.phase.value === 'idle'))"
            :return-to="`/session/${props.id}`"
            :message="handoffMessage"
          />
          <q-btn v-if="live.needsAudioUnlock.value" outline :label="t('handoff.unlock')" @click="unlock" />
          <div v-if="live.error.value && !(platform.kind === 'telegram' && live.fallback.value)" class="text-negative text-center" role="alert">
            {{ live.error.value }}
          </div>
        </div>

        <div v-if="inCall" class="volume-control">
          <q-btn
            v-if="$q.screen.lt.sm" flat round dense
            :icon="live.volume.value ? mdiVolumeHigh : mdiVolumeOff"
            :aria-label="t('session.volume')" :aria-expanded="volumeExpanded"
            @click="volumeExpanded = !volumeExpanded"
          />
          <div v-if="!$q.screen.lt.sm || volumeExpanded" class="volume-scale">
            <q-icon :name="mdiVolumeHigh" aria-hidden="true" />
            <input
              v-model.number="live.volume.value" type="range" min="0" max="100"
              :aria-label="t('session.volume')" :aria-valuetext="live.volume.value + '%'" />
            <q-icon :name="mdiVolumeOff" aria-hidden="true" />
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

        <InterviewHintPanel
          v-model="hintOpen" :answer="displayedHint" :pending="hintPending"
          :message="hintMessage" :next-ready="nextHintReady"
          @hide="hint.reset" @next="showNextHint" @retry="hint.load"
        />

        <div class="column items-center q-gutter-y-sm full-width session-controls">
          <template v-if="live.phase.value === 'idle' || live.phase.value === 'dropped'">
            <q-btn
              size="lg"
              no-caps
              unelevated
              rounded
              class="q-px-xl app-action app-mobile-wide"
              :label="live.phase.value === 'dropped' ? t('session.rejoin') : t('session.join')"
              @click="join"
            />
            <div class="text-caption text-grey-5 text-center">
              {{ t('session.equipment') }}
            </div>
          </template>

          <q-spinner v-else-if="live.phase.value === 'connecting'" size="32px" />

          <q-btn
            v-else-if="live.phase.value === 'ended'"
            class="app-action app-mobile-wide"
            size="lg"
            no-caps
            unelevated
            rounded
            :label="t('session.openReport')"
            @click="goToReport"
          />

          <template v-else>
            <div class="row items-center justify-between full-width session-primary-controls">
              <q-btn
                round
                size="lg"
                unelevated class="app-fab"
                :color="live.micEnabled.value ? 'primary' : 'negative'"
                :aria-pressed="live.micEnabled.value"
                :icon="live.micEnabled.value ? mdiMicrophone : mdiMicrophoneOff"
                :aria-label="live.micEnabled.value ? t('session.micOff') : t('session.micOn')"
                @click="live.setMic(!live.micEnabled.value)"
              />
              <q-btn
                round
                size="lg"
                unelevated class="app-fab"
                :color="subtitles ? 'primary' : 'grey-9'"
                :aria-pressed="subtitles"
                :icon="subtitles ? mdiClosedCaption : mdiClosedCaptionOutline"
                :aria-label="t('session.captions')"
                @click="subtitles = !subtitles"
              />
              <q-btn
                round
                size="lg"
                unelevated class="app-fab" color="negative"
                :icon="mdiPhoneHangup"
                :aria-label="t('session.endInterview')"
                @click="confirmEnd"
              />
            </div>
            <div class="session-secondary-controls full-width" :class="{ 'session-secondary-controls--single': !hintsEnabled }">
              <q-btn
                v-if="hintsEnabled"
                outline round class="app-fab app-action-outline"
                :icon="mdiLightbulbOutline" :aria-label="t('session.hint')" :title="t('session.hint')"
                :disable="!canHint"
                @click="hintOpen = true"
              />
              <q-btn
                outline round class="app-fab app-action-outline"
                :icon="mdiReplay"
                :aria-label="t('session.repeat')" :title="t('session.repeat')"
                @click="ask('repeat')"
              />
            </div>
          </template>
        </div>
      </q-page>
    </q-page-container>
    <div v-if="waitingForGreeting" class="session-startup" role="status" aria-live="polite">
      <q-spinner size="64px" />
      <p>{{ live.micPending.value ? t('session.allowMic') : t('session.waitingForInterviewer') }}</p>
    </div>
  </q-layout>
</template>

<style scoped lang="scss">
.session-page {
  max-width: 560px;
  margin: 0 auto;
  height: var(--tg-viewport-stable-height, 100dvh);
  display: grid;
  grid-template-rows: auto auto minmax(0, 1fr) auto;
  gap: 12px;
  overflow: hidden;
  padding-inline: clamp(20px, 5vw, 32px);
  padding-top: max(16px, var(--app-session-safe-top, 0px));
  padding-bottom: max(16px, env(safe-area-inset-bottom), var(--app-session-safe-bottom, 0px));
}

.telegram-session .session-page {
  --app-session-safe-top: max(env(safe-area-inset-top, 0px), var(--app-tg-top));
  --app-session-safe-bottom: max(env(safe-area-inset-bottom, 0px), var(--app-tg-bottom));
}

.volume-control {
  position: absolute;
  right: 4px;
  top: 50%;
  transform: translateY(-50%);
  z-index: 1;
}
.volume-scale {
  background: var(--q-dark);
  border-radius: 12px;
  display: grid;
  justify-items: center;
  gap: 4px;
}
.volume-control input {
  writing-mode: vertical-lr;
  direction: rtl;
  height: clamp(50px, 14dvh, 110px);
  width: 24px;
  accent-color: #f5be65;
}
.session-page:has(.volume-control) .captions { padding-right: 24px; }
.captions {
  font-size: clamp(18px, 4.5vw, 22px);
  line-height: 1.5;
}
.session-primary-controls {
  padding-inline: 8px;
  gap: 16px;
}
.session-secondary-controls {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  justify-items: center;
  padding-inline: 38px;
}
.session-secondary-controls--single { grid-template-columns: 1fr; }
.session-status {
  padding-top: 24px;
  padding-bottom: 8px;
}
.session-startup {
  position: fixed;
  inset: 0;
  z-index: 6000;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 24px;
  padding: 24px;
  background: #111a17;
  color: #f5be65;
  text-align: center;
  font-size: 20px;
}
.sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  padding: 0;
  margin: -1px;
  overflow: hidden;
  clip-path: inset(50%);
  white-space: nowrap;
}
.session-controls :deep(.q-btn[aria-pressed="false"]) {
  box-shadow: inset 0 0 0 3px var(--app-muted);
}

.captions {
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  overflow-wrap: anywhere;
  max-width: 560px;
  padding: 8px;
  scroll-padding-block: 8px;
}

@media (max-width: 599px) {
  .session-page { padding-inline: 24px; }
}

@media (max-height: 500px) {
  .session-page {
    gap: 6px;
    padding-top: max(8px, var(--app-session-safe-top, 0px));
    padding-bottom: max(8px, var(--app-session-safe-bottom, 0px));
  }
  .session-status {
    padding-top: 4px;
    padding-bottom: 0;
    flex-direction: row;
    justify-content: center;
    column-gap: 12px;
  }
  .session-controls :deep(.q-btn) {
    font-size: 13px;
  }
}

</style>
