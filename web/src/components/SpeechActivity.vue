<script setup lang="ts">
defineProps<{ speaker: 'agent' | 'user' | 'idle'; levels: readonly number[] }>()
</script>

<template>
  <div class="speech-activity" :class="`speech-activity--${speaker}`" aria-hidden="true">
    <span v-for="bar in 7" :key="bar" :style="{ height: `${10 + 90 * Math.min(1, Math.max(0, levels[bar - 1] ?? 0))}%` }" />
  </div>
</template>

<style scoped>
.speech-activity {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 9px;
  width: 200px;
  height: clamp(52px, 8dvh, 76px);
  color: var(--app-muted);
}
.speech-activity span {
  width: 14px;
  height: 10%;
  border-radius: 8px;
  background: currentColor;
  transition: height 70ms linear, background-color 180ms ease;
}
.speech-activity--agent { color: #f5be65; }
.speech-activity--user { color: #9ee4cd; }
@media (max-height: 500px) {
  .speech-activity { height: 40px; }
}
@media (prefers-reduced-motion: reduce) {
  .speech-activity span { transition: none; }
}
</style>
