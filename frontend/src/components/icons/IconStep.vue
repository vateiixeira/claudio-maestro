<script setup lang="ts">
// An empty box to tick: a step that is the person's before closing the conversation.
withDefaults(defineProps<{ size?: number }>(), { size: 14 })
</script>

<template>
  <svg :width="size" :height="size" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linejoin="round" class="shrink-0" aria-hidden="true">
    <rect x="4.500" y="4.500" width="15" height="15" rx="3.500" />
  </svg>
</template>
