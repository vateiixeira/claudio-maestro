<script setup lang="ts">
// The fermata of a score: the music stops until the conductor lets it go. The one sign of "waiting for you" in the app;
// without the dot (`open`) it is a plain wait, with nothing new.
withDefaults(defineProps<{ size?: number; open?: boolean; strokeWidth?: number }>(), { size: 14, open: false, strokeWidth: 2.6 })
</script>

<template>
  <svg :width="size" :height="size" viewBox="0 0 24 24" fill="none" stroke="currentColor" :stroke-width="strokeWidth" stroke-linecap="round" class="shrink-0" aria-hidden="true">
    <path d="M2.5 18a9.5 9.5 0 0 1 19 0" /><circle v-if="!open" cx="12" cy="16.6" r="2.9" fill="currentColor" stroke="none" />
  </svg>
</template>
