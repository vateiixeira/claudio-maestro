<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { RouterLink } from 'vue-router'
import { fill } from '../../../bots/texts'
import { CANCEL, OPEN_AUTOMATION, WAIT_NO_DEADLINE, WAIT_UNTIL } from '../../../automations/texts'
import {
  RUN_LEAD_WAIT_OVER, WAIT_AFTER_30_DAYS, WAIT_CANCELLED, WAIT_HAPPENED, WAIT_NOTHING_BY, WAIT_THEN, WAIT_THEN_AT, WAIT_THEN_ONCE,
  WAIT_THEN_ONCE_BY, WAIT_WAITING, WAIT_WAITS_FOR,
} from '../../../automations/textsChat'
import { clockText, formatWaitTime } from '../../../automations/when'
import { useAutomationsStore } from '../../../stores/automations'
import type { AutomationFacts, AutomationSavedCard, NoticeItem, WaitEndedCard } from '../../../types/conversation'
import AutomationRowFrame from './AutomationRowFrame.vue'
import { automationRoutes } from './links'
import { cancelledWaits, ensureAutomations, minuteText, useChatItems, useNow } from './chatState'
import { hasEvents, waitEndedCard } from '../../../automations/waitState'

// A wait or a reminder in the chat: the line made when it was created ("Esperando"), which becomes "Cancelada" or "Espera encerrada"
// as the wait goes. The card `wait-ended` of the same automation only tells this line how it ended; when the chat has no line of the
// wait (it was made in another chat, or the line is gone), the card is its own line.

const props = defineProps<{ item: NoticeItem }>()

const store = useAutomationsStore()
const { items } = useChatItems()
const busy = ref(false)

onMounted(() => { void ensureAutomations() })

const own = computed(() => props.item.automation_card as AutomationSavedCard | WaitEndedCard)
const facts = computed<AutomationFacts>(() => own.value.automation)
const live = computed(() => store.byId(facts.value.id))
const ended = computed<WaitEndedCard | null>(() =>
  own.value?.presentation === 'wait-ended' ? own.value : waitEndedCard(items.value, facts.value.id),
)

const name = computed(() => live.value?.name ?? facts.value.name)
const deadline = computed<number | null>(() => live.value?.once?.by ?? facts.value.once?.by ?? null)
const events = computed(() => hasEvents(live.value?.on ?? facts.value.on))

// How it ended, when the card says so; a cancelled wait has its own state (the card is what brings it back after a reload).
const finished = computed(() => (ended.value && ended.value.ending.kind !== 'cancelled' ? ended.value : null))
const cancelledAt = computed(() =>
  live.value?.cancelledWaitAt
  ?? (ended.value?.ending.kind === 'cancelled' ? ended.value.ending.at : null)
  ?? cancelledWaits.get(facts.value.id)
  ?? null,
)
// The clock moves once a minute, and only while there is a deadline in the future to wait for.
const now = useNow(() => deadline.value !== null && deadline.value > Date.now() && !finished.value && cancelledAt.value === null)

type WaitState = 'waiting' | 'cancelled' | 'ended' | 'past' | 'over'
const state = computed<WaitState>(() => {
  if (finished.value) return 'ended'
  if (cancelledAt.value !== null) return 'cancelled'
  if (deadline.value !== null && deadline.value <= now.value) return 'past'
  if (store.loaded && !live.value) return 'over'
  return 'waiting'
})

const lead = computed(() => (state.value === 'waiting' ? WAIT_WAITING : state.value === 'cancelled' ? WAIT_CANCELLED : RUN_LEAD_WAIT_OVER))
const status = computed(() => {
  if (state.value === 'waiting') return deadline.value === null ? WAIT_NO_DEADLINE : fill(WAIT_UNTIL, { time: formatWaitTime(deadline.value, now.value) })
  const card = finished.value
  if (state.value !== 'ended' || !card) return ''
  if (card.ending.kind === 'expired') return WAIT_AFTER_30_DAYS
  if (card.ending.kind === 'event') return WAIT_HAPPENED
  return hasEvents(card.automation.on) ? fill(WAIT_NOTHING_BY, { time: formatWaitTime(card.ending.at, now.value) }) : ''
})
// The time of what the line says: when it was made, when it was cancelled, how it ended, or the deadline that passed.
const time = computed(() => {
  if (state.value === 'waiting') return props.item.at ? minuteText(props.item.at * 1000) : null
  if (state.value === 'cancelled') return minuteText(cancelledAt.value!)
  if (state.value === 'ended') return minuteText(finished.value!.ending.at)
  return deadline.value !== null ? clockText(deadline.value) : null
})

const waitsFor = computed(() => (deadline.value === null ? WAIT_NO_DEADLINE : formatWaitTime(deadline.value, now.value)))
const then = computed(() => {
  if (deadline.value === null) return WAIT_THEN_ONCE
  const at = clockText(deadline.value)
  return fill(events.value ? WAIT_THEN_ONCE_BY : WAIT_THEN_AT, { time: at })
})

const open = ref(false)

async function cancel(): Promise<void> {
  if (busy.value) return
  busy.value = true
  const id = facts.value.id
  // The line says "Cancelada" before the list drops the automation, or it would flash "Espera encerrada".
  cancelledWaits.set(id, Date.now())
  try {
    if (!(await store.remove(id))) cancelledWaits.delete(id)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <AutomationRowFrame
    data-kind="wait"
    mark="deadline"
    :lead="lead"
    :name="name"
    :status="status"
    :time="time"
    :open="open"
    @update:open="open = $event"
  >
    <dl v-if="state === 'waiting'" class="m-0 flex flex-col gap-1.5">
      <div data-test="wait-waits-for" class="flex flex-col">
        <dt class="cap text-fg-subtle">{{ WAIT_WAITS_FOR }}</dt>
        <dd class="m-0">{{ waitsFor }}</dd>
      </div>
      <div data-test="wait-then" class="flex flex-col">
        <dt class="cap text-fg-subtle">{{ WAIT_THEN }}</dt>
        <dd class="m-0">{{ then }}</dd>
      </div>
    </dl>
    <p v-else-if="state !== 'cancelled'" data-test="wait-waits-for" class="m-0 text-[0.8125rem] text-fg-muted">{{ WAIT_WAITS_FOR }} {{ waitsFor }}</p>
    <div v-if="live || state === 'waiting'" class="flex flex-wrap items-center gap-x-4 gap-y-1 text-[0.8125rem]">
      <RouterLink v-if="live" data-test="wait-open-automation" :to="automationRoutes.automation(facts.id)" class="text-fg-muted underline hover:text-fg focus-visible:outline-2 focus-visible:outline-primary">{{ OPEN_AUTOMATION }}</RouterLink>
      <button
        v-if="state === 'waiting'"
        type="button"
        data-test="wait-cancel"
        :disabled="busy"
        class="h-8 cursor-pointer rounded-md border border-line-strong bg-transparent px-2.5 text-[0.8125rem] text-fg pointer-coarse:h-11 hover:bg-elevated focus-visible:outline-2 focus-visible:outline-primary disabled:cursor-default disabled:opacity-50"
        @click="cancel"
      >{{ CANCEL }}</button>
    </div>
  </AutomationRowFrame>
</template>
