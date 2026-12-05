<script setup lang="ts">
import type { DisplayState } from '../types/api'

// Green arc spinning while it works (still under reduced motion), grey check when finished. In the background (the turn
// ended, a command or subagent still runs): a still dashed green ring with a dot, never the orange of "needs you".
// Waiting has two shapes, so the difference never rests on color alone: an orange triangle with "!" when it needs you,
// and with `quiet` (a plain wait, nothing new) a grey outline triangle without the "!".
// `quiet` on running (a count of zero) stops the arc and greys it out; the shape stays the same.
withDefaults(defineProps<{ display: DisplayState; size?: number; quiet?: boolean }>(), { size: 12, quiet: false })
</script>

<template>
  <span
    class="flex shrink-0 items-center justify-center"
    :style="{ width: `${size}px` }"
    :data-shape="display === 'running' ? 'spinner' : display === 'background' ? 'background' : display === 'waiting' ? (quiet ? 'triangle-quiet' : 'triangle') : 'check'"
    :data-quiet="display === 'running' && quiet ? 'true' : undefined"
    aria-hidden="true"
  >
    <svg
      :width="size"
      :height="size"
      viewBox="0 0 24 24"
      fill="none"
      :class="display === 'running' ? (quiet ? 'stroke-fg-subtle' : 'stroke-primary motion-safe:animate-spin') : display === 'background' ? 'stroke-primary' : display === 'waiting' ? (quiet ? 'stroke-fg-subtle' : 'stroke-secondary') : 'stroke-fg-muted'"
      stroke-width="2.4"
      stroke-linecap="round"
      stroke-linejoin="round"
    >
      <path v-if="display === 'running'" d="M12 3a9 9 0 1 1-9 9" />
      <template v-else-if="display === 'background'">
        <circle cx="12" cy="12" r="9" stroke-dasharray="3 3.6" />
        <circle cx="12" cy="12" r="2.2" class="fill-primary" stroke="none" />
      </template>
      <template v-else-if="display === 'waiting'">
        <path d="M12 3 2 20h20L12 3z" />
        <template v-if="!quiet">
          <line x1="12" y1="10" x2="12" y2="14" />
          <line x1="12" y1="17" x2="12" y2="17.01" />
        </template>
      </template>
      <path v-else d="M5 12.5 10 17 19 7" />
    </svg>
  </span>
</template>
