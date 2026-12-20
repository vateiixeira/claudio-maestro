<script setup lang="ts">
import { computed, inject } from 'vue'
import { useBotsStore } from '../../stores/bots'
import { useSessionsStore } from '../../stores/sessions'
import BotGitHub from '../bots/BotGitHub.vue'
import { useConversationStore } from '../../stores/conversation'
import { SESSION_ID_KEY } from '../../stores/changesPanel'
import type { NoticeItem } from '../../types/conversation'
import AutomationResultRow from '../automations/chat/AutomationResultRow.vue'
import AutomationRunRow from '../automations/chat/AutomationRunRow.vue'
import AutomationSavedRow from '../automations/chat/AutomationSavedRow.vue'
import AutomationWaitRow from '../automations/chat/AutomationWaitRow.vue'
import BotTidyNoteLine from '../bots/routines/BotTidyNoteLine.vue'
import { hasWaitRow } from '../../automations/waitState'
import ItemNoteLine from './ItemNoteLine.vue'
import MemoryCard from './MemoryCard.vue'

const props = defineProps<{ item: NoticeItem }>()

const sessionId = inject(SESSION_ID_KEY, null)
const offeredBot = computed(() => {
  const id = sessionId?.value
  if (props.item.presentation !== 'connector-offer' || !id) return null
  const bots = useBotsStore()
  if (!bots.settings.enabled) return null
  const listed = useSessionsStore().find(id)?.bot
  const bot = bots.bySession(id)
  const botId = listed?.id ?? bot?.id
  if (!botId) return null
  const closed = listed?.closed ?? bots.chats[botId]?.some((chat) => chat.sessionId === id && chat.closed)
  return { id: botId, cannotSend: closed || (bot?.paused ?? listed?.paused) }
})

/**
 * Which line of an automation this notice is (null: a plain notice). The order is the one of the Orca: a wait that was made, a run
 * that did not start, a wait that ended, an automation that was saved, the result of a run. A notice whose card is not one of these
 * (a newer backend) stays the plain text.
 */
const automationLine = computed<'wait' | 'not-started' | 'wait-ended' | 'saved' | 'result' | 'tidy-up' | null>(() => {
  const { presentation, automation_card: card, automation_result: result } = props.item
  if (presentation === 'automation-result' && result) return 'result'
  if (!card || card.presentation !== presentation) return null
  if (card.presentation === 'automation-saved') return card.automation.once != null ? 'wait' : 'saved'
  if (card.presentation === 'automation-run-not-started') return 'not-started'
  if (card.presentation === 'tidy-up') return card.tidyUp?.botId ? 'tidy-up' : null
  return card.presentation === 'wait-ended' ? 'wait-ended' : null
})

// The card that says a wait ended only tells the line of that wait how it ended: with the line in the chat, it has nothing to add.
const covered = computed(() => {
  const card = props.item.automation_card
  if (automationLine.value !== 'wait-ended' || card?.presentation !== 'wait-ended' || !sessionId?.value) return false
  return hasWaitRow(useConversationStore().get(sessionId.value)?.items ?? [], card.automation.id)
})
</script>

<template>
  <MemoryCard v-if="item.memory" :memory="item.memory" />
  <BotGitHub
    v-else-if="offeredBot && sessionId"
    :key="`${sessionId}:${item.id}`"
    :bot-id="offeredBot.id"
    :session-id="sessionId"
    :offer-id="item.id"
    :connected-at-offer="item.automation_card?.presentation === 'connector-offer' ? item.automation_card.connectedAtOffer : undefined"
    :cannot-send="offeredBot.cannotSend"
  />
  <ItemNoteLine v-else-if="item.item_note" :item="item" />
  <AutomationResultRow v-else-if="automationLine === 'result'" :item="item" />
  <AutomationRunRow v-else-if="automationLine === 'not-started'" :item="item" />
  <AutomationWaitRow v-else-if="automationLine === 'wait' || (automationLine === 'wait-ended' && !covered)" :item="item" />
  <BotTidyNoteLine v-else-if="automationLine === 'tidy-up'" :item="item" />
  <AutomationSavedRow v-else-if="automationLine === 'saved'" :item="item" />
  <div v-else-if="automationLine === 'wait-ended'" data-test="wait-ended-covered" hidden />
  <div
    v-else
    :data-level="item.level"
    :role="item.level === 'error' ? 'alert' : undefined"
    class="py-[3px] text-[0.84375rem] leading-[1.6] whitespace-pre-wrap [overflow-wrap:anywhere]"
    :class="{
      'text-fg-muted': item.level === 'info',
      'text-secondary-soft': item.level === 'warning',
      'text-diff-del-fg': item.level === 'error',
    }"
  >{{ item.text }}</div>
</template>
