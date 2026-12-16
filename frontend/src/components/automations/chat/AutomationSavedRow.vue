<script setup lang="ts">
import { computed, onMounted } from 'vue'
import { fill } from '../../../bots/texts'
import { PAUSED, RUNS_ON_EVENTS } from '../../../automations/texts'
import { SAVED_CREATED, SAVED_ON_AGENT, SAVED_PAUSED_NOTE, SAVED_RESULTS_IN_RUNS, SAVED_UPDATED } from '../../../automations/textsChat'
import { upcomingAt } from '../../../automations/when'
import { useAutomationsStore } from '../../../stores/automations'
import type { AutomationSavedCard, NoticeItem } from '../../../types/conversation'
import AutomationCardDetails from './AutomationCardDetails.vue'
import AutomationRowFrame from './AutomationRowFrame.vue'
import { ensureAutomations, minuteText, useCardDisclosure } from './chatState'

// "Automação criada" / "Automação alterada": the review card of an automation made or changed in this chat. The line says what was
// saved; opened, it shows the automation as it is now (`AutomationCardDetails`), not as it was when the card was written.

/** `dtstart` of an automation that starts on events only (`schedule.EVENT_ONLY_DTSTART`). */
const EVENT_ONLY_DTSTART = 253_370_764_800_000

const props = defineProps<{ item: NoticeItem }>()

const store = useAutomationsStore()
const card = computed(() => props.item.automation_card as AutomationSavedCard)
const facts = computed(() => card.value.automation)
const live = computed(() => store.byId(facts.value.id))
const { open, set } = useCardDisclosure(props.item.id)

onMounted(() => { void ensureAutomations() })

const name = computed(() => live.value?.name ?? facts.value.name)
const enabled = computed(() => live.value?.enabled ?? facts.value.enabled !== false)
const onlyEvents = computed(() => !facts.value.rrule || facts.value.dtstart >= EVENT_ONLY_DTSTART)
const mark = computed(() => (onlyEvents.value ? 'event' : 'schedule'))

/** The schedule in words: the one the list has, else (the list does not know it) the next time the card remembers. */
const schedule = computed(() => {
  if (live.value) return live.value.schedule ?? (live.value.on?.length ? RUNS_ON_EVENTS : null)
  if (onlyEvents.value) return facts.value.on?.length ? RUNS_ON_EVENTS : null
  return facts.value.nextRunAt && enabled.value ? upcomingAt(facts.value.nextRunAt, Date.now()) : null
})
const model = computed(() => live.value?.bot?.agentSetup?.model ?? null)

const lead = computed(() => (card.value.kind === 'updated' ? SAVED_UPDATED : SAVED_CREATED))
const status = computed(() => (enabled.value ? schedule.value : PAUSED))
const note = computed(() => [
  schedule.value,
  model.value ? fill(SAVED_ON_AGENT, { name: model.value }) : null,
  SAVED_RESULTS_IN_RUNS,
  enabled.value ? null : SAVED_PAUSED_NOTE,
].filter((part) => part).join(' · '))
const time = computed(() => (props.item.at ? minuteText(props.item.at * 1000) : null))
</script>

<template>
  <AutomationRowFrame
    data-kind="saved"
    :mark="mark"
    :lead="lead"
    :name="name"
    :status="status"
    :time="time"
    :open="open"
    @update:open="set"
  >
    <template #note>{{ note }}</template>
    <AutomationCardDetails :automation-id="facts.id" :name="name" />
  </AutomationRowFrame>
</template>
