<script setup lang="ts">
// The arm of a metronome. Swinging: something is running. `still`: it goes on in the background, after the turn ended.
// Under reduced motion the arm stays tilted, which still tells it from every other sign.
withDefaults(defineProps<{ size?: number; still?: boolean }>(), { size: 14, still: false })
</script>

<template>
  <svg :width="size" :height="size" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" class="shrink-0 overflow-visible" aria-hidden="true">
    <g :class="still ? 'pendulum-still' : 'pendulum'">
      <path :d="still ? 'M12 2v10.500' : 'M12 2v11'" />
      <circle cx="12" cy="17.500" :r="still ? 4.200 : 4.500" :fill="still ? 'none' : 'currentColor'" :stroke="still ? 'currentColor' : 'none'" />
    </g>
  </svg>
</template>
