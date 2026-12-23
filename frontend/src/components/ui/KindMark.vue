<script setup lang="ts">
import type { Identity } from '../../identity'

// The emoji of a category on a tile of its own color (see `identity.ts`). Drawn by CSS (`data-emoji`), so it is not text: a
// screen reader, a copy and a search of the page get only the name, which is always written beside it.
withDefaults(defineProps<{ identity: Pick<Identity, 'emoji' | 'color'>; size?: number; bare?: boolean }>(), { size: 24, bare: false })
</script>

<template>
  <span
    class="emoji inline-grid shrink-0 place-items-center select-none"
    :class="bare ? '' : 'rounded-md'"
    :style="{
      width: `${size}px`,
      height: `${size}px`,
      fontSize: `${Math.round(size * (bare ? 0.88 : 0.7))}px`,
      backgroundColor: bare ? undefined : `color-mix(in srgb, ${identity.color} 26%, transparent)`,
    }"
    :data-emoji="identity.emoji"
    aria-hidden="true"
  />
</template>
