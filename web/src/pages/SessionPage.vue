<script setup lang="ts">
import {
  mdiClosedCaption,
  mdiClosedCaptionOutline,
  mdiMicrophone,
  mdiMicrophoneOff,
  mdiPhoneHangup,
  mdiReplay,
  mdiSpeedometerSlow,
} from '@mdi/js'
import { useQuasar } from 'quasar'
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'

import { api, type SessionSummary } from '@/api/client'
import { useLiveSession } from '@/composables/live-session'
import { formatClock } from '@/shared/format'

const props = defineProps<{ id: string }>()
const $q = useQuasar()
const router = useRouter()

const live = useLiveSession(() => props.id)
const session = ref<SessionSummary | null>(null)
const subtitles = ref(true)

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
      return 'Готовы начать?'
    case 'connecting':
      return 'Подключаемся…'
    case 'reconnecting':
      return 'Связь прервалась, восстанавливаем…'
    case 'dropped':
      return 'Соединение потеряно'
    case 'ended':
      return 'Интервью завершено'
    default:
      if (live.micPending.value) {
        return 'Разрешите доступ к микрофону'
      }
      return live.agentSpeaking.value
        ? 'Интервьюер говорит'
        : live.userSpeaking.value
          ? 'Вас слышно'
          : 'Слушаю вас'
  }
})

const orbClass = computed(() => ({
  'orb--agent': live.phase.value === 'live' && live.agentSpeaking.value,
  'orb--user': live.phase.value === 'live' && live.userSpeaking.value,
  'orb--idle': live.phase.value !== 'live',
}))

const inCall = computed(() => ['live', 'reconnecting'].includes(live.phase.value))

async function ask(kind: 'repeat' | 'simplify'): Promise<void> {
  if (!(await live.request(kind))) {
    $q.notify({ type: 'warning', message: 'Интервьюер сейчас не отвечает, попробуйте ещё раз' })
  }
}

function confirmEnd(): void {
  $q.dialog({
    title: 'Завершить интервью?',
    message: 'Мы сразу построим отчёт по тому, что вы успели обсудить.',
    cancel: { label: 'Продолжить', flat: true, noCaps: true },
    ok: { label: 'Завершить', color: 'negative', noCaps: true },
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
      <q-page class="column items-center justify-between q-pa-md session-page">
        <div class="full-width row items-center justify-between">
          <q-btn
            v-if="!inCall"
            flat
            no-caps
            color="white"
            label="← Назад"
            :to="{ name: 'setup' }"
          />
          <span v-else />
          <div class="text-h6" aria-live="off">{{ remaining }}</div>
        </div>

        <div class="column items-center q-gutter-y-md">
          <div class="orb" :class="orbClass" aria-hidden="true" />
          <div class="text-h6" role="status">{{ status }}</div>
          <div v-if="live.error.value" class="text-negative text-center" role="alert">
            {{ live.error.value }}
          </div>
        </div>

        <div v-if="subtitles && inCall" class="captions full-width" aria-live="polite">
          <div
            v-for="c in live.captions.value"
            :key="c.id"
            class="q-mb-xs"
            :class="[c.who === 'you' ? 'text-right text-grey-5' : 'text-white', { 'text-italic': !c.final }]"
          >
            {{ c.text }}
          </div>
        </div>
        <div v-else class="captions" />

        <div class="column items-center q-gutter-y-md full-width">
          <template v-if="live.phase.value === 'idle' || live.phase.value === 'dropped'">
            <q-btn
              color="primary"
              size="lg"
              no-caps
              unelevated
              rounded
              class="q-px-xl"
              :label="live.phase.value === 'dropped' ? 'Вернуться к интервью' : 'Подключиться'"
              @click="live.connect"
            />
            <div class="text-caption text-grey-5 text-center">
              Понадобится микрофон. Лучше надеть наушники.
            </div>
          </template>

          <q-spinner v-else-if="live.phase.value === 'connecting'" size="32px" />

          <q-btn
            v-else-if="live.phase.value === 'ended'"
            color="primary"
            size="lg"
            no-caps
            unelevated
            rounded
            label="Открыть отчёт"
            @click="goToReport"
          />

          <template v-else>
            <div class="row q-gutter-md justify-center">
              <q-btn
                round
                size="lg"
                :color="live.micEnabled.value ? 'grey-9' : 'negative'"
                :icon="live.micEnabled.value ? mdiMicrophone : mdiMicrophoneOff"
                :aria-label="live.micEnabled.value ? 'Выключить микрофон' : 'Включить микрофон'"
                @click="live.setMic(!live.micEnabled.value)"
              />
              <q-btn
                round
                size="lg"
                color="grey-9"
                :icon="subtitles ? mdiClosedCaption : mdiClosedCaptionOutline"
                aria-label="Субтитры"
                @click="subtitles = !subtitles"
              />
              <q-btn
                round
                size="lg"
                color="negative"
                :icon="mdiPhoneHangup"
                aria-label="Завершить интервью"
                @click="confirmEnd"
              />
            </div>
            <div class="row q-gutter-sm justify-center">
              <q-btn
                outline
                no-caps
                color="white"
                :icon="mdiReplay"
                label="Повторите"
                @click="ask('repeat')"
              />
              <q-btn
                outline
                no-caps
                color="white"
                :icon="mdiSpeedometerSlow"
                label="Проще"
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
  min-height: 100dvh;
}

.captions {
  min-height: 96px;
  max-width: 560px;
  font-size: 1.05rem;
  line-height: 1.4;
}

.orb {
  width: 144px;
  height: 144px;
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
