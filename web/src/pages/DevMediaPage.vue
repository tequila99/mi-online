<script setup lang="ts">
import { onBeforeUnmount, ref } from 'vue'
import { Room } from 'livekit-client'
import { api } from '@/api/client'

const result = ref('')
const sessionId = ref('')
let stream: MediaStream | undefined
let context: AudioContext | undefined
let room: Room | undefined
let audio: HTMLAudioElement | undefined
function stop(): void {
  audio?.pause()
  audio = undefined
  stream?.getTracks().forEach((track) => track.stop())
  stream = undefined
  void context?.close()
  context = undefined
  void room?.disconnect()
  room = undefined
}
async function testMedia(): Promise<void> {
  stop()
  try {
    context = new AudioContext()
    audio = new Audio(new URL('../assets/media-test.wav', import.meta.url).href)
    await Promise.all([context.resume(), audio.play()])
    stream = await navigator.mediaDevices.getUserMedia({ audio: true })
    const analyser = context.createAnalyser()
    context.createMediaStreamSource(stream).connect(analyser)
    const samples = new Uint8Array(analyser.fftSize)
    await new Promise((resolve) => setTimeout(resolve, 1000))
    analyser.getByteTimeDomainData(samples)
    result.value = `Microphone: ${stream.getAudioTracks()[0]?.readyState}; signal peak: ${Math.max(...samples.map((v) => Math.abs(v - 128)))}; audio context: ${context.state}. Confirm that you heard the tone.`
  } catch (error) { result.value = String(error) }
}
async function connect(): Promise<void> {
  try {
    const { data } = await api.POST('/api/sessions/{session_id}/token', { params: { path: { session_id: sessionId.value } } })
    if (!data) throw new Error('Sign in and enter an existing session ID first')
    void room?.disconnect()
    room = new Room()
    await room.connect(data.url, data.token)
    result.value = `LiveKit: ${room.state}`
  } catch (error) { result.value = String(error) }
}
onBeforeUnmount(stop)
</script>

<template>
  <main class="q-pa-lg">
    <h1>Android WebView media diagnostics</h1>
    <p>Debug build only. A LiveKit check starts the interview and reserves its quota.</p>
    <q-btn label="Microphone and sound" @click="testMedia" />
    <q-btn label="Stop" @click="stop" />
    <p><input type="file" accept="application/pdf" aria-label="Choose a PDF" /></p>
    <q-input v-model="sessionId" label="Interview ID" />
    <q-btn label="Connect to LiveKit" :disable="!sessionId" @click="connect" />
    <p role="status">{{ result }}</p>
  </main>
</template>
