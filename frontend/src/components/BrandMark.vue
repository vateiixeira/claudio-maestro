<script setup lang="ts">
// The mark: three staff lines and the baton crossing them, its tip on the note that is about to sound.
withDefaults(defineProps<{ size?: number }>(), { size: 24 })
</script>

<template>
  <svg :width="size" :height="size" viewBox="0 0 24 24" fill="none" class="shrink-0" stroke-linecap="round" aria-hidden="true">
    <path d="M2 8h20M2 13h20M2 18h20" class="stroke-fg-subtle" stroke-width="1.3" />
    <path d="M5 21.5 18.2 5.4" class="stroke-primary" stroke-width="2.4" />
    <circle cx="19" cy="4.4" r="2.6" class="fill-primary" />
  </svg>
</template>
