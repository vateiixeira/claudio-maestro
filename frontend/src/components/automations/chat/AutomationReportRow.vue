<script setup lang="ts">
import { computed, inject, ref } from 'vue'
import { RouterLink } from 'vue-router'
import { botRoute } from '../../../bots/routes'
import { fill } from '../../../bots/texts'
import { ROUND_REPORT, ROUND_REPORT_OPEN_CHAT } from '../../../bots/textsChat'
import { RESULT_OPEN_RUN, RUN_QUEUED_STATUS } from '../../../automations/textsChat'
import { onCodeCopyClick } from '../../../conversation/codeCopy'
import { MESSAGE_FOCUS_KEY } from '../../../conversation/find'
import { renderMarkdown } from '../../../conversation/markdown'
import { useSessionsStore } from '../../../stores/sessions'
import type { AutomationResultOrigin, UserItem } from '../../../types/conversation'
import AutomationRowFrame, { type AutomationMark } from './AutomationRowFrame.vue'
import { automationRoutes } from './links'
import { minuteText, useChatItems } from './chatState'

// What a round of an automation told the bot's Home Chat: a message the Maestro sent, not the person's, so a line
// `Resultado de "nome"` and, opened, the words. The bot's comment comes as its own reply.

const props = defineProps<{ item: UserItem }>()

const { sessionId } = useChatItems()
const sessions = useSessionsStore()
const focus = inject(MESSAGE_FOCUS_KEY, ref<string | null>(null))

const origin = computed(() => props.item.origin as AutomationResultOrigin)
// The backend writes `Resultado de "<name>":` and a blank line before the words. The name there is the one of the moment the
// message went, which the origin may not have any more.
const HEADER = /^Resultado de ".*":\n\n/
// Safe: markdown-it runs with `html: false`, so raw HTML in the words is escaped.
const html = computed(() => renderMarkdown(props.item.text.replace(HEADER, ''), { sessionId: sessionId.value ?? undefined }))

const mark = computed<AutomationMark>(() => {
  const { trigger } = origin.value
  return trigger === 'event' || trigger === 'manual' ? trigger : 'schedule'
})
const time = computed(() => {
  const at = props.item.at ? props.item.at * 1000 : origin.value.dispatchedAt
  return at === null ? null : minuteText(at)
})

// The message does not say which conversation the round is: the lists do, by its run. Without it, the run's page leads there.
const round = computed(() => sessions.withBots.find((s) => s.automation_run?.run_id === origin.value.runId && s.bot) ?? null)

const open = ref(false)
</script>

<template>
  <AutomationRowFrame
    data-kind="report"
    :data-item-id="item.id"
    tabindex="-1"
    :class="focus === item.id ? 'ring-2 ring-primary' : ''"
    :mark="mark"
    :lead="fill(ROUND_REPORT, { name: origin.name })"
    :status="item.pending ? RUN_QUEUED_STATUS : null"
    :time="time"
    :open="open"
    @update:open="open = $event"
  >
    <div data-test="report-body" class="markdown text-[0.84375rem] leading-[1.6] [overflow-wrap:anywhere]" @click="onCodeCopyClick" v-html="html" />
    <div class="text-xs">
      <RouterLink
        v-if="round"
        data-test="report-open-chat"
        :to="botRoute(round.bot!.id, round.session_id)"
        class="inline-block rounded text-fg-muted underline pointer-coarse:py-3 hover:text-fg focus-visible:outline-2 focus-visible:outline-primary"
      >{{ ROUND_REPORT_OPEN_CHAT }}</RouterLink>
      <RouterLink
        v-else
        data-test="report-open-run"
        :to="automationRoutes.run(origin.runId)"
        class="inline-block rounded text-fg-muted underline pointer-coarse:py-3 hover:text-fg focus-visible:outline-2 focus-visible:outline-primary"
      >{{ RESULT_OPEN_RUN }}</RouterLink>
    </div>
  </AutomationRowFrame>
</template>
