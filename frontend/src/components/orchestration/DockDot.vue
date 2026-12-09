<script setup lang="ts">
import type { DockTone } from '../../orchestration/dockState'

// The colored dot of a worker or of the pill. Working is a dotted ring that turns (still when the person asks for less motion).
defineProps<{ tone: DockTone }>()
</script>

<template>
  <span
    data-test="worker-dock-dot"
    aria-hidden="true"
    class="inline-block size-2.5 shrink-0 rounded-full"
    :class="{
      'bg-diff-del-fg': tone === 'red',
      'bg-warning-soft': tone === 'yellow',
      'bg-primary': tone === 'green',
      'bg-fg-subtle': tone === 'gray',
      'border-2 border-dotted border-primary motion-safe:animate-spin': tone === 'working',
    }"
  />
</template>
