<script setup lang="ts">
import { computed } from 'vue'
import { renderMarkdown } from '../../../conversation/markdown'
import type { BotItem } from '../../../types/api'

// A sketch: it shows what the bot asked, as markdown, and nothing else. The task of the question (choices, "Outra…", held
// answers, the steps) replaces this file and keeps these props, events and `handleKey`, so the screens can already use it.
const props = defineProps<{
  item: BotItem
  /** The name of the bot that asked. */
  botName: string
  /** The answer cannot be sent now (a send in flight, the bot paused). */
  disabled: boolean
}>()
defineEmits<{
  /** `text` is the answer; `answers` the event of the question it answers (`e41`); `skipped` the lines left open. */
  answer: [answer: { text: string; answers: string; skipped: string[] }]
  /** The person wants to answer in the comment box (to attach images). */
  toBox: []
}>()

const html = computed(() => (props.item.question ? renderMarkdown(props.item.question.text) : ''))

defineExpose({
  /** The keys of the question (1 to 9 pick an option, Enter sends...). `true` when it used the key. The sketch uses none. */
  handleKey(_event: KeyboardEvent): boolean {
    return false
  },
})
</script>

<template>
  <div v-if="item.question" data-test="item-question" :data-bot="botName" :aria-disabled="disabled ? 'true' : undefined" class="markdown text-sm" v-html="html" />
</template>
