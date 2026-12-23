<script setup lang="ts">
// One line icon per screen, for the bar of the phone and the "Mais" sheet (the header of the desktop is text only).
withDefaults(defineProps<{ id: string; size?: number }>(), { size: 22 })
const PATHS: Record<string, string> = {
  start: 'M4 11.5 12 5l8 6.5V19a1 1 0 0 1-1 1h-4.5v-5h-5v5H5a1 1 0 0 1-1-1z',
  inbox: 'M4 13h4.5l1.5 2.5h4L15.500 13H20M4 13l2.500-7.500h11L20 13v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1z',
  conversations: 'M5 5h14a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1h-7l-4.500 3.500V16H5a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1zM8 9h8M8 12h5',
  projects: 'M3.500 7.500a1.500 1.500 0 0 1 1.500-1.500h4l2 2h8a1.500 1.500 0 0 1 1.500 1.500v8a1.500 1.500 0 0 1-1.500 1.500H5a1.500 1.500 0 0 1-1.500-1.500z',
  deliveries: 'M4.500 8 12 4l7.500 4v8L12 20l-7.500-4zM4.500 8 12 12l7.500-4M12 12v8',
  bots: 'M6 9h12a1 1 0 0 1 1 1v8a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1v-8a1 1 0 0 1 1-1zM12 9V5.500M9.500 13v1.500M14.500 13v1.500M12 5.500h.01',
  automations: 'M12 6.500a7 7 0 1 1 0 14 7 7 0 0 1 0-14zM12 10v3.500l2.500 1.500M9.500 3.500h5',
  dashboard: 'M5 19V11M10 19V5M15 19v-6M20 19V8.500',
  preferences: 'M4 8h9M17 8h3M4 16h3M11 16h9M15 6v4M9 14v4',
  more: 'M4 7h16M4 12h16M4 17h10',
}
</script>

<template>
  <svg :width="size" :height="size" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" class="shrink-0" aria-hidden="true"><path :d="PATHS[id] ?? PATHS.more" /></svg>
</template>
