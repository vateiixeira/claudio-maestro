<script setup lang="ts">
import BotAvatar from './BotAvatar.vue'
import type { SessionBot } from '../../types/api'

// The bot of a conversation in a list, where the project would be: its face at 16 px and its name (the face is hidden from
// screen readers: the name beside it already says it).
defineProps<{ bot: Pick<SessionBot, 'name' | 'mascot' | 'color'> }>()
</script>

<template>
  <span data-test="bot-tag" class="flex min-w-0 items-center gap-1.5 text-xs text-fg-muted">
    <BotAvatar :bot="bot" :size="16" aria-hidden="true" />
    <span data-test="bot-tag-name" class="min-w-0 truncate">{{ bot.name }}</span>
  </span>
</template>
