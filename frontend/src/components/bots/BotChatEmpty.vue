<script setup lang="ts">
import { computed } from 'vue'
import { fill } from '../../bots/texts'
import { CHAT_EMPTY_SUBTITLE } from '../../bots/textsChat'
import type { Bot } from '../../types/api'
import BotAvatar from './BotAvatar.vue'

// The chat of a bot with nothing said yet: its face, its name and what the first paragraph of its SOUL.md says it is.
const props = defineProps<{
  bot: Pick<Bot, 'name' | 'mascot' | 'color'>
  /** The description of the bot (`Bot.description`); null while the SOUL.md is still the template. */
  description?: string | null
}>()

const text = computed(() => props.description?.trim() || fill(CHAT_EMPTY_SUBTITLE, { name: props.bot.name }))
</script>

<template>
  <div data-test="bot-chat-empty" class="flex flex-col items-center gap-3 px-4 py-10 text-center">
    <BotAvatar :bot="bot" :size="96" />
    <h2 data-test="bot-chat-empty-name" class="m-0 text-xl font-semibold tracking-[-0.015em] text-fg">{{ bot.name }}</h2>
    <p data-test="bot-chat-empty-text" class="m-0 max-w-[46ch] text-sm leading-relaxed text-fg-muted">{{ text }}</p>
  </div>
</template>
