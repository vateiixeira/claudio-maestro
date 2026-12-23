<script setup lang="ts">
import { computed, ref } from 'vue'
import { RouterLink } from 'vue-router'
import { fill } from '../../../bots/texts'
import { onCodeCopyClick } from '../../../conversation/codeCopy'
import { renderMarkdown } from '../../../conversation/markdown'
import {
  RESULT_CLEARED, RESULT_COULD_NOT_FINISH, RESULT_FINISHED, RESULT_NOT_READ, RESULT_OPEN_RUN, RESULT_READ, RUN_LEAD_EVENT, RUN_LEAD_SCHEDULED,
} from '../../../automations/textsChat'
import type { AutomationResultNote, NoticeItem } from '../../../types/conversation'
import AutomationRowFrame from './AutomationRowFrame.vue'
import { automationRoutes } from './links'
import { minuteText, useChatItems } from './chatState'

// The note a run leaves in the bot's Home Chat when its result goes there: "Agendada · nome · Terminou", and opened, the words the run
// ended with. The bot reads it with the person's next message; the line says whether that happened.

const props = defineProps<{ item: NoticeItem }>()

const { sessionId } = useChatItems()
const note = computed(() => props.item.automation_result as AutomationResultNote)
const event = computed(() => note.value.trigger === 'event')
const failed = computed(() => note.value.outcome === 'couldNotFinish')

// Safe: markdown-it runs with `html: false`, so raw HTML in the result is escaped.
const html = computed(() => renderMarkdown(note.value.result ?? '', { sessionId: sessionId.value ?? undefined }))
const readNote = computed(() => {
  const name = note.value.botName
  if (note.value.readWith) return fill(RESULT_READ, { name })
  return fill(note.value.cleared ? RESULT_CLEARED : RESULT_NOT_READ, { name })
})

const open = ref(false)
</script>

<template>
  <AutomationRowFrame
    data-kind="result"
    :mark="event ? 'event' : 'schedule'"
    :lead="event ? RUN_LEAD_EVENT : RUN_LEAD_SCHEDULED"
    :name="note.automationName"
    :status="failed ? RESULT_COULD_NOT_FINISH : RESULT_FINISHED"
    :time="note.at ? minuteText(note.at) : null"
    :failed="failed"
    :open="open"
    @update:open="open = $event"
  >
    <div data-test="result-body" class="markdown text-[0.84375rem] leading-[1.6]" @click="onCodeCopyClick" v-html="html" />
    <p data-test="result-read-note" class="m-0 text-[0.8125rem] text-fg-muted">{{ readNote }}</p>
    <div class="text-xs">
      <RouterLink data-test="result-open-run" :to="automationRoutes.run(note.runId)" class="inline-block rounded text-fg-muted underline pointer-coarse:py-3 hover:text-fg focus-visible:outline-2 focus-visible:outline-primary">{{ RESULT_OPEN_RUN }}</RouterLink>
    </div>
  </AutomationRowFrame>
</template>
