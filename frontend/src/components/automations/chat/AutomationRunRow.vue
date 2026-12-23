<script setup lang="ts">
import { computed, inject, onMounted, ref } from 'vue'
import { RouterLink } from 'vue-router'
import { sendRunAgain } from '../../../api/automations'
import { ApiError, errorMessage } from '../../../api/http'
import { fill } from '../../../bots/texts'
import { MESSAGE_FOCUS_KEY } from '../../../conversation/find'
import { OPEN_AUTOMATION } from '../../../automations/texts'
import {
  RUN_ACCESSIBLE, RUN_COPY_INSTRUCTIONS, RUN_COULD_NOT_START, RUN_DEADLINE_REACHED, RUN_DUE, RUN_DUE_RAN, RUN_ERROR, RUN_INSTRUCTIONS,
  RUN_LEAD_EVENT, RUN_LEAD_MANUAL, RUN_LEAD_SCHEDULED, RUN_LEAD_WAIT_OVER, RUN_QUEUED_STATUS, RUN_SEND_AGAIN, RUN_SENT_AGAIN, RUN_SHOW_ALL,
  RUN_SHOW_LESS, WAIT_HAPPENED,
} from '../../../automations/textsChat'
import { LATE_MS } from '../runs/display'
import { useAutomationsStore } from '../../../stores/automations'
import { useNoticeStore } from '../../../stores/notice'
import type { GitHubRunPlace, RunTrigger } from '../../../types/automations'
import type { AutomationNotStartedCard, AutomationRunOrigin, NoticeItem, UserItem } from '../../../types/conversation'
import AutomationRowFrame, { type AutomationMark } from './AutomationRowFrame.vue'
import { automationRoutes } from './links'
import { ensureAutomations, minuteText, sentAgainRuns, useChatItems } from './chatState'
import { hasWaitRow, waitEndedCard } from '../../../automations/waitState'

// A run of an automation in the chat: the message it sent ("Agendada · nome", or "Na fila" while the chat is busy) and the card of a
// run that never started ("Não começou · nome", with "Enviar de novo"). Both say why the run came and show the instructions it carries.

/** Instructions longer than this are cut until "Mostrar tudo". */
const CUT_LINES = 6
const CUT_CHARS = 480

const props = defineProps<{ item: UserItem | NoticeItem }>()

const store = useAutomationsStore()
const notice = useNoticeStore()
const { items } = useChatItems()
const focus = inject(MESSAGE_FOCUS_KEY, ref<string | null>(null))

onMounted(() => { void ensureAutomations() })

interface RunFacts {
  runId: string
  automationId: string
  name: string
  trigger: RunTrigger
  place?: GitHubRunPlace | null
  scheduledFor: number | null
  dispatchedAt: number | null
  /** The words the run sent, or was to send. */
  text: string
  error: string | null
  /** A wait made the run (the card remembers it; a message does not). */
  wait: boolean
}

const notStarted = computed<AutomationNotStartedCard | null>(() => {
  const card = props.item.type === 'notice' ? props.item.automation_card : null
  return card?.presentation === 'automation-run-not-started' ? card : null
})
const run = computed<RunFacts>(() => {
  const card = notStarted.value
  if (card) {
    return {
      runId: card.run.runId, automationId: card.run.automation.id, name: card.run.automation.name, trigger: card.run.trigger,
      place: card.run.place, scheduledFor: card.run.scheduledFor ?? null, dispatchedAt: null, text: card.text, error: card.error, wait: card.run.automation.once != null,
    }
  }
  const user = props.item as UserItem
  const origin = user.origin as AutomationRunOrigin
  return {
    runId: origin.runId, automationId: origin.automationId, name: origin.name, trigger: origin.trigger, scheduledFor: origin.scheduledFor,
    place: origin.place, dispatchedAt: origin.dispatchedAt, text: user.text, error: null, wait: false,
  }
})

const place = computed(() => run.value.trigger === 'event' ? run.value.place : null)
const placeLabel = computed(() => {
  const value = place.value
  if (!value) return ''
  const names = { pr: 'PR', issue: 'Issue', run: 'Execução' }
  return `${names[value.kind]} ${value.repo}#${value.number}`
})
const placeHref = computed(() => {
  if (!place.value?.url) return null
  try {
    const url = new URL(place.value.url)
    return url.origin === 'https://github.com' && !url.username && !url.password ? url.href : null
  } catch {
    return null
  }
})

const live = computed(() => store.byId(run.value.automationId))
const queued = computed(() => props.item.type === 'user' && props.item.pending === true)
// A message does not say that a wait sent it: the list does (while the wait is there), `firedWaits` (once it ran) or a card of the chat.
const isWait = computed(() =>
  run.value.wait
  || live.value?.once != null
  || store.firedWaits.includes(run.value.automationId)
  || hasWaitRow(items.value, run.value.automationId)
  || waitEndedCard(items.value, run.value.automationId) !== null,
)

const lead = computed(() => {
  if (notStarted.value) return RUN_COULD_NOT_START
  if (isWait.value) return RUN_LEAD_WAIT_OVER
  if (run.value.trigger === 'manual') return RUN_LEAD_MANUAL
  return run.value.trigger === 'event' ? RUN_LEAD_EVENT : RUN_LEAD_SCHEDULED
})
const mark = computed<AutomationMark>(() => {
  if (isWait.value) return 'deadline'
  if (run.value.trigger === 'manual') return 'manual'
  return run.value.trigger === 'event' ? 'event' : 'schedule'
})

const isLate = computed(() => {
  const { scheduledFor, dispatchedAt } = run.value
  return scheduledFor !== null && dispatchedAt !== null && dispatchedAt - scheduledFor > LATE_MS
})
const deadlineTime = computed(() => run.value.scheduledFor ?? run.value.dispatchedAt)
const schedule = computed(() => live.value?.schedule ?? '')

/** The facts after the name: what made the run come, as a person would say it. */
const status = computed(() => {
  if (notStarted.value) return ''
  if (queued.value) return RUN_QUEUED_STATUS
  const { trigger, scheduledFor, dispatchedAt } = run.value
  if (isWait.value) {
    if (trigger === 'event') return WAIT_HAPPENED
    return deadlineTime.value === null ? RUN_DEADLINE_REACHED : `${RUN_DEADLINE_REACHED}, ${minuteText(deadlineTime.value)}`
  }
  if (trigger !== 'scheduled') return ''
  if (isLate.value) return fill(RUN_DUE_RAN, { due: minuteText(scheduledFor!), ran: minuteText(dispatchedAt!) })
  return schedule.value
})

/** The short reason of the accessible name. */
const reason = computed(() => {
  if (notStarted.value) return RUN_COULD_NOT_START
  if (queued.value) return RUN_QUEUED_STATUS
  const { trigger, scheduledFor } = run.value
  if (isWait.value) return trigger === 'event' ? WAIT_HAPPENED : RUN_DEADLINE_REACHED
  if (trigger !== 'scheduled') return ''
  return scheduledFor !== null ? fill(RUN_DUE, { time: minuteText(scheduledFor) }) : schedule.value
})
const label = computed(() => {
  const text = fill(RUN_ACCESSIBLE, { label: lead.value, name: run.value.name, reason: reason.value })
  // Without a reason the template leaves ". ." at its end.
  return reason.value ? text : text.replace(/\.\s+\.$/, '.')
})
const time = computed(() => {
  const at = run.value.dispatchedAt ?? notStarted.value?.at ?? (props.item.at ? props.item.at * 1000 : null)
  return at === null ? null : minuteText(at)
})

const open = ref(false)
const showAll = ref(false)
const long = computed(() => run.value.text.split('\n').length > CUT_LINES || run.value.text.length > CUT_CHARS)
const highlighted = computed(() => props.item.type === 'user' && focus.value === props.item.id)

async function copy(): Promise<void> {
  try {
    await navigator.clipboard.writeText(run.value.text)
  } catch {
    // Without permission the instructions stay on screen to be copied by hand.
  }
}

const sending = ref(false)
const sentAgain = computed(() => sentAgainRuns.has(run.value.runId))
// "Enviar de novo" is for a wait that did not start; the backend sends the card once and refuses the second try.
const canSendAgain = computed(() => notStarted.value !== null && isWait.value && !sentAgain.value)

async function sendAgain(): Promise<void> {
  if (sending.value || sentAgain.value) return
  sending.value = true
  const id = run.value.runId
  try {
    await sendRunAgain(id)
    sentAgainRuns.add(id)
  } catch (failure) {
    if (failure instanceof ApiError && failure.data?.code === 'already_sent') sentAgainRuns.add(id)
    else notice.show(errorMessage(failure))
  } finally {
    sending.value = false
  }
}
</script>

<template>
  <AutomationRowFrame
    data-kind="run"
    :data-item-id="item.id"
    :data-state="notStarted ? 'not-started' : queued ? 'queued' : 'ran'"
    :class="highlighted ? 'ring-2 ring-primary' : ''"
    :mark="mark"
    :lead="lead"
    :name="run.name"
    :status="status"
    :time="time"
    :failed="notStarted !== null"
    :label="label"
    :open="open"
    @update:open="open = $event"
  >
    <template #aside>
      <button
        v-if="canSendAgain"
        type="button"
        data-test="run-send-again"
        :disabled="sending"
        class="h-6 shrink-0 cursor-pointer rounded-md border border-line-strong bg-transparent px-2 text-xs text-fg hover:bg-elevated focus-visible:outline-2 focus-visible:outline-primary disabled:cursor-default disabled:opacity-50"
        @click="sendAgain"
      >{{ RUN_SEND_AGAIN }}</button>
      <span v-else-if="notStarted && sentAgain" data-test="run-sent-again" class="shrink-0 text-[0.8125rem] text-fg-muted">{{ RUN_SENT_AGAIN }}</span>
    </template>
    <template v-if="placeLabel" #note>
      <a
        v-if="placeHref"
        data-test="run-place"
        :href="placeHref"
        target="_blank"
        rel="noopener noreferrer"
        class="rounded text-info-soft underline focus-visible:outline-2 focus-visible:outline-primary"
      >{{ placeLabel }}</a>
      <span v-else data-test="run-place">{{ placeLabel }}</span>
    </template>
    <div v-if="run.error" class="flex flex-col">
      <h4 data-test="run-error-title" class="cap m-0 text-fg-subtle">{{ RUN_ERROR }}</h4>
      <p data-test="run-error" class="m-0 text-diff-del-fg [overflow-wrap:anywhere]">{{ run.error }}</p>
    </div>
    <div class="flex flex-col gap-1">
      <h4 data-test="run-instructions-title" class="cap m-0 text-fg-subtle">{{ RUN_INSTRUCTIONS }}</h4>
      <div
        data-test="run-instructions"
        class="rounded-md border border-line bg-bg px-3 py-2 text-xs leading-relaxed whitespace-pre-wrap text-fg-muted [overflow-wrap:anywhere]"
        :class="long && !showAll ? 'line-clamp-6' : ''"
      >{{ run.text }}</div>
    </div>
    <div class="flex flex-wrap items-center gap-x-4 gap-y-1 text-[0.8125rem]">
      <button
        v-if="long"
        type="button"
        data-test="run-show-all"
        :aria-expanded="showAll"
        class="cursor-pointer border-none bg-transparent p-0 text-fg-muted underline hover:text-fg focus-visible:outline-2 focus-visible:outline-primary"
        @click="showAll = !showAll"
      >{{ showAll ? RUN_SHOW_LESS : RUN_SHOW_ALL }}</button>
      <button
        type="button"
        data-test="run-copy"
        class="cursor-pointer border-none bg-transparent p-0 text-fg-muted underline hover:text-fg focus-visible:outline-2 focus-visible:outline-primary"
        @click="copy"
      >{{ RUN_COPY_INSTRUCTIONS }}</button>
      <RouterLink
        v-if="notStarted && live"
        data-test="run-open-automation"
        :to="automationRoutes.automation(run.automationId)"
        class="text-fg-muted underline hover:text-fg focus-visible:outline-2 focus-visible:outline-primary"
      >{{ OPEN_AUTOMATION }}</RouterLink>
    </div>
  </AutomationRowFrame>
</template>
