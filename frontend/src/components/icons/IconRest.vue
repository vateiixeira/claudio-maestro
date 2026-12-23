<script setup lang="ts">
// The rest of a score: the line and the block that sits on it. The conversation answered and was read; nobody is asked for anything.
withDefaults(defineProps<{ size?: number }>(), { size: 14 })
</script>

<template>
  <svg :width="size" :height="size" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" class="shrink-0" aria-hidden="true">
    <path d="M3 16h18" />
    <path d="M7.500 9.500h9V16h-9z" fill="currentColor" stroke-width="1" stroke-linejoin="round" />
  </svg>
</template>
