<script setup lang="ts">
import { computed, reactive, ref, useId } from 'vue'
import { toMinute, upcomingAt } from '../../../automations/when'
import { minutesOf, tidyChanges, tidyLine } from '../../../bots/routines'
import { fill } from '../../../bots/texts'
import { MAESTRO_MUST_RUN, MEMORY_UPKEEP, TIDY_EVERY_LABELS, TIDY_NOW, TIDYING } from '../../../bots/textsRoutines'
import {
  TIDY_ABOUT, TIDY_HELP, TIDY_HOW_OFTEN, TIDY_LAST, TIDY_LAST_LINE, TIDY_LAST_LINE_ONE, TIDY_NOT_YET, TIDY_REVIEW, TIDY_TURNED_OFF_LINE,
} from '../../../bots/textsRoutineSettings'
import { useMinuteClock } from '../../../minuteClock'
import { useBotRoutinesStore } from '../../../stores/botRoutines'
import { useBotsStore } from '../../../stores/bots'
import type { TidyEvery, TidyUpView } from '../../../types/botRoutines'
import OptionMenu, { type MenuOption } from '../../session/OptionMenu.vue'
import ToggleSwitch from '../../ui/ToggleSwitch.vue'
import BotTidyReview from './BotTidyReview.vue'

// The memory upkeep (the tidy-up) in the settings of a bot (marco 53): the switch, how often, the last tidy-up with its review and
// "Arrumar agora". Saves the same way as the Look around: only the key that changed, the value asked for until the answer.
const props = defineProps<{ botId: string }>()

/** How many failed tidy-ups in a row turn it off (the backend's `TURN_OFF_AFTER`). */
const TURN_OFF_AFTER = 10

const bots = useBotsStore()
const routines = useBotRoutinesStore()
const now = useMinuteClock()
const TITLE_ID = useId()

const bot = computed(() => bots.byId(props.botId))
const saved = computed(() => bot.value?.tidy_up ?? { on: false, every: 'night' as const })
const view = computed<TidyUpView | null>(() => routines.tidy[props.botId] ?? null)

type Pending = { on?: boolean; every?: TidyEvery }
const pending = reactive<Pending>({})
const lastCall: Partial<Record<keyof Pending, number>> = {}
let calls = 0

function shown<K extends keyof Pending>(key: K): NonNullable<Pending[K]> {
  return (key in pending ? pending[key] : saved.value[key]) as NonNullable<Pending[K]>
}

async function change<K extends keyof Pending>(key: K, value: NonNullable<Pending[K]>): Promise<void> {
  const call = ++calls
  lastCall[key] = call
  pending[key] = value
  try {
    await routines.setTidyUp(props.botId, { [key]: value })
  } finally {
    if (lastCall[key] === call) delete pending[key]
  }
}

const on = computed(() => shown('on'))
const every = computed(() => shown('every'))

const line = computed(() => tidyLine(
  { setting: { ...saved.value, on: on.value, every: every.value }, last: view.value?.last ?? null, running: false, turnedOff: null, error: null },
  now.value,
))
const everyOptions: MenuOption[] = (Object.keys(TIDY_EVERY_LABELS) as TidyEvery[]).map((value) => ({ value, label: TIDY_EVERY_LABELS[value] }))

const last = computed(() => view.value?.last ?? null)
const lastText = computed(() => {
  const summary = last.value
  if (!summary) return null
  const count = tidyChanges(summary)
  return fill(count === 1 ? TIDY_LAST_LINE_ONE : TIDY_LAST_LINE, {
    when: upcomingAt(toMinute(summary.at), now.value), minutes: minutesOf(summary.tookMs), count,
  })
})

const turnedOff = computed(() => (!on.value && view.value?.turnedOff ? fill(TIDY_TURNED_OFF_LINE, { count: TURN_OFF_AFTER, error: view.value.turnedOff }) : null))
const error = computed(() => (on.value ? view.value?.error ?? null : null))

const tidying = computed(() => routines.tidying.has(props.botId) || view.value?.running === true)
const paused = computed(() => bot.value?.paused === true)
const reviewing = ref(false)

const row = 'flex flex-wrap items-center gap-4 border-b border-line py-3'
</script>

<template>
  <section id="tidy-up" data-test="tidy-up-section" class="flex flex-col" :aria-labelledby="TITLE_ID">
    <div :class="row">
      <div class="min-w-48 flex-1">
        <h3 :id="TITLE_ID" tabindex="-1" data-test="tidy-up-title" data-section-head class="m-0 text-sm font-medium text-fg focus-visible:outline-2 focus-visible:outline-primary">{{ MEMORY_UPKEEP }}</h3>
        <p data-test="tidy-up-line" class="m-0 text-xs text-fg-muted">{{ line }}</p>
      </div>
      <ToggleSwitch data-test="tidy-up-on" :model-value="on" :label="MEMORY_UPKEEP" @update:model-value="change('on', $event)" />
    </div>

    <template v-if="!on">
      <p v-if="turnedOff" data-test="tidy-up-turned-off" role="status" class="m-0 py-3 text-sm text-diff-del-fg">{{ turnedOff }}</p>
      <p v-else data-test="tidy-up-about" class="m-0 py-3 text-sm text-fg-muted">{{ TIDY_ABOUT }}</p>
    </template>

    <template v-else>
      <div :class="[row, 'items-start']">
        <div class="min-w-48 flex-1">
          <div class="text-sm font-medium text-fg">{{ TIDY_HOW_OFTEN }}</div>
          <p class="m-0 text-xs text-fg-muted">{{ TIDY_HELP }}</p>
        </div>
        <OptionMenu
          :name="TIDY_HOW_OFTEN"
          :text="TIDY_EVERY_LABELS[every]"
          :options="everyOptions"
          :selected="every"
          @select="(value) => value !== every && change('every', value as TidyEvery)"
        />
      </div>

      <div class="flex flex-col gap-0.5 border-b border-line py-3">
        <template v-if="lastText">
          <div class="text-sm font-medium text-fg">{{ TIDY_LAST }}</div>
          <p class="m-0 text-xs text-fg-muted">
            <span data-test="tidy-up-last">{{ lastText }}</span>
            <template v-if="last"> · <button
              type="button"
              data-test="tidy-up-review"
              class="cursor-pointer border-0 bg-transparent p-0 text-xs text-primary underline hover:no-underline focus-visible:outline-2 focus-visible:outline-primary"
              @click="reviewing = true"
            >{{ TIDY_REVIEW }}</button></template>
          </p>
        </template>
        <p v-else data-test="tidy-up-last" class="m-0 text-xs text-fg-muted">{{ TIDY_NOT_YET }}</p>
      </div>

      <p v-if="error" data-test="tidy-up-error" role="status" class="m-0 pt-3 text-sm text-diff-del-fg">{{ error }}</p>
      <p class="m-0 pt-3 text-xs text-fg-muted">{{ MAESTRO_MUST_RUN }}</p>
      <div class="pt-3">
        <button
          type="button"
          data-test="tidy-up-now"
          :disabled="tidying || paused"
          class="h-9 cursor-pointer rounded-lg border border-line-strong bg-transparent px-3.5 text-sm font-medium text-fg hover:bg-card focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary disabled:cursor-default disabled:opacity-50"
          @click="routines.tidyNow(botId)"
        >{{ tidying ? TIDYING : TIDY_NOW }}</button>
      </div>
    </template>

    <BotTidyReview v-if="reviewing" :bot-id="botId" :from-chat="false" @close="reviewing = false" />
  </section>
</template>
