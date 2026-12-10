<script setup lang="ts">
import { computed } from 'vue'
import { mascotUrl } from '../../bots/mascots'
import { COLLAPSED_NEEDS_YOU, ROW_PAUSED, ROW_REPLYING, ROW_UNREAD } from '../../bots/texts'
import type { Bot } from '../../types/api'

export type BotBadge = 'replying' | 'needs_you' | 'paused' | 'unread'

// The face of a bot: its mascot on a rounded tile in the bot's color. The color is the bot's identity and never says a state;
// the badge in the corner does, and has a shape of its own for each state, so nothing rests on color alone:
// a ring that turns (replying), an orange triangle (needs you), two bars (paused) and a dot (unread).
// The ring stops turning under `prefers-reduced-motion`.
const props = defineProps<{
  bot: Pick<Bot, 'mascot' | 'color' | 'name'>
  size: 16 | 20 | 24 | 32 | 48 | 96
  badge?: BotBadge | null
  /** The name is written beside the face: the picture adds nothing for a screen reader (empty `alt`). */
  decorative?: boolean
}>()

const BADGES: Record<BotBadge, { shape: string; label: string }> = {
  replying: { shape: 'spinner', label: ROW_REPLYING },
  needs_you: { shape: 'triangle', label: COLLAPSED_NEEDS_YOU },
  paused: { shape: 'bars', label: ROW_PAUSED },
  unread: { shape: 'dot', label: ROW_UNREAD },
}

const url = computed(() => mascotUrl(props.bot.mascot))
const badgeSize = computed(() => Math.max(9, Math.round(props.size * 0.42)))
</script>

<template>
  <span
    data-test="bot-avatar"
    class="relative inline-flex shrink-0"
    :style="{ width: `${size}px`, height: `${size}px` }"
  >
    <span
      data-test="bot-avatar-tile"
      class="flex h-full w-full items-center justify-center overflow-hidden rounded-[24%] ring-1 ring-inset ring-black/10"
      :style="{ backgroundColor: bot.color }"
    >
      <img v-if="url" :src="url" :alt="decorative ? '' : bot.name" draggable="false" class="h-full w-full object-contain" />
      <span v-else-if="!decorative" class="sr-only">{{ bot.name }}</span>
    </span>
    <span
      v-if="badge"
      data-test="bot-badge"
      role="img"
      :data-shape="BADGES[badge].shape"
      :aria-label="BADGES[badge].label"
      :title="BADGES[badge].label"
      class="absolute -bottom-[2px] -right-[2px] flex items-center justify-center rounded-full bg-surface"
      :style="{ width: `${badgeSize}px`, height: `${badgeSize}px` }"
    >
      <svg
        v-if="badge === 'replying'"
        viewBox="0 0 24 24"
        fill="none"
        class="h-full w-full stroke-primary motion-safe:animate-spin"
        stroke-width="3.2"
        stroke-linecap="round"
        aria-hidden="true"
      ><path d="M12 3a9 9 0 1 1-9 9" /></svg>
      <svg
        v-else-if="badge === 'needs_you'"
        viewBox="0 0 24 24"
        class="h-full w-full fill-secondary stroke-secondary"
        stroke-width="2.4"
        stroke-linejoin="round"
        aria-hidden="true"
      ><path d="M12 3 2 20h20L12 3z" /></svg>
      <svg
        v-else-if="badge === 'paused'"
        viewBox="0 0 24 24"
        class="h-full w-full fill-fg-muted"
        aria-hidden="true"
      ><rect x="6" y="5" width="4.2" height="14" rx="1" /><rect x="13.8" y="5" width="4.2" height="14" rx="1" /></svg>
      <svg
        v-else
        viewBox="0 0 24 24"
        class="h-full w-full fill-info"
        aria-hidden="true"
      ><circle cx="12" cy="12" r="6" /></svg>
    </span>
  </span>
</template>
