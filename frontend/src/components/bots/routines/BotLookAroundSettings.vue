<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref, useId, watch } from 'vue'
import { LOOK_EVERY_LABELS, LOOK_AROUND, LOOK_NOW, LOOKING, MAESTRO_MUST_RUN } from '../../../bots/textsRoutines'
import {
  LOOK_ABOUT, LOOK_FIRST_AT, LOOK_FIRST_LATER, LOOK_FOCUS, LOOK_FOCUS_HELP, LOOK_FOCUS_PLACEHOLDER, LOOK_HOW_OFTEN, LOOK_LAST,
  LOOK_LAST_LINE, LOOK_LAST_LINE_ONE, LOOK_PLAN_NOTE, LOOK_WEEKDAYS,
} from '../../../bots/textsRoutineSettings'
import { lookLine, minutesOf } from '../../../bots/routines'
import { fill } from '../../../bots/texts'
import { formatWaitTime, upcomingAt } from '../../../automations/when'
import { useMinuteClock } from '../../../minuteClock'
import { useBotRoutinesStore } from '../../../stores/botRoutines'
import { useBotsStore } from '../../../stores/bots'
import type { LookAroundEvery } from '../../../types/botRoutines'
import OptionMenu, { type MenuOption } from '../../session/OptionMenu.vue'
import ToggleSwitch from '../../ui/ToggleSwitch.vue'

// The Look around in the settings of a bot (marco 53): the switch, how often, weekdays only, what to look for, the last look and
// "Olhar agora". Every field saves by itself, only the key that changed goes in the request, and the screen shows the value it asked
// for until the answer (a refusal takes the saved value back; the store says why in the notice).
const props = defineProps<{ botId: string }>()

const FOCUS_MAX = 500

const bots = useBotsStore()
const routines = useBotRoutinesStore()
const now = useMinuteClock()
const TITLE_ID = useId()
const FOCUS_ID = useId()

const bot = computed(() => bots.byId(props.botId))
const look = computed(() => bot.value?.look_around ?? { on: false, every: 'every-4h' as const, weekdaysOnly: true, focus: '' })
const upNext = computed(() => routines.upNext[props.botId] ?? null)
const state = computed(() => upNext.value?.state ?? null)

// What was asked for and the backend has not answered yet; a newer choice for the same field keeps its own value.
type Pending = { on?: boolean; every?: LookAroundEvery; weekdaysOnly?: boolean }
const pending = reactive<Pending>({})
const lastCall: Partial<Record<keyof Pending, number>> = {}
let calls = 0

function shown<K extends keyof Pending>(key: K): NonNullable<Pending[K]> {
  return (key in pending ? pending[key] : look.value[key]) as NonNullable<Pending[K]>
}

async function change<K extends keyof Pending>(key: K, value: NonNullable<Pending[K]>): Promise<void> {
  const call = ++calls
  lastCall[key] = call
  pending[key] = value
  try {
    await routines.setLookAround(props.botId, { [key]: value })
  } finally {
    if (lastCall[key] === call) delete pending[key]
  }
}

const on = computed(() => shown('on'))
const every = computed(() => shown('every'))
const weekdaysOnly = computed(() => shown('weekdaysOnly'))

const line = computed(() => lookLine({ ...look.value, on: on.value, every: every.value }, state.value, now.value))
const everyOptions: MenuOption[] = (Object.keys(LOOK_EVERY_LABELS) as LookAroundEvery[]).map((value) => ({ value, label: LOOK_EVERY_LABELS[value] }))

// --- What to look for ---------------------------------------------------------------------------------

const savedFocus = computed(() => look.value.focus ?? '')
const focusText = ref(savedFocus.value)
const typing = ref(false)
// The bot can change the focus from the chat: the field follows, unless the person is writing in it.
watch(savedFocus, (value) => {
  if (!typing.value) focusText.value = value
})

// Enter and the blur that follows it are one confirmation.
let sending: string | null = null

async function commitFocus(): Promise<void> {
  const next = focusText.value.trim()
  if (next === savedFocus.value.trim()) {
    focusText.value = savedFocus.value
    return
  }
  if (next === sending) return
  sending = next
  const done = await routines.setLookAround(props.botId, { focus: next === '' ? null : next })
  sending = null
  if (!done) focusText.value = savedFocus.value
}

function leaveFocus(): void {
  typing.value = false
  void commitFocus()
}

onBeforeUnmount(() => {
  if (focusText.value.trim() !== savedFocus.value.trim()) void commitFocus()
})

// --- The last look, the error, the button ------------------------------------------------------------

const lastLine = computed(() => {
  const current = state.value
  if (!current) return null
  if (current.lastLookedAt !== undefined) {
    const count = upNext.value?.items.length ?? 0
    return {
      label: LOOK_LAST,
      text: fill(count === 1 ? LOOK_LAST_LINE_ONE : LOOK_LAST_LINE, {
        when: formatWaitTime(current.lastLookedAt, now.value), minutes: minutesOf(current.tookMs ?? 0), count,
      }),
    }
  }
  if (current.nextAt !== undefined) return { label: null, text: fill(LOOK_FIRST_AT, { time: upcomingAt(current.nextAt, now.value) }) }
  return { label: null, text: LOOK_FIRST_LATER }
})

const error = computed(() => state.value?.error ?? null)

const looking = computed(() => routines.looking.has(props.botId) || state.value?.running === true)
const paused = computed(() => bot.value?.paused === true)

const row = 'flex flex-wrap items-center gap-4 border-b border-line py-3'
</script>

<template>
  <section id="look-around" data-test="look-around-section" class="flex flex-col" :aria-labelledby="TITLE_ID">
    <div :class="row">
      <div class="min-w-48 flex-1">
        <h3 :id="TITLE_ID" tabindex="-1" data-test="look-around-title" data-section-head class="m-0 text-sm font-medium text-fg focus-visible:outline-2 focus-visible:outline-primary">{{ LOOK_AROUND }}</h3>
        <p data-test="look-around-line" class="m-0 text-xs text-fg-muted">{{ line }}</p>
      </div>
      <ToggleSwitch data-test="look-around-on" :model-value="on" :label="LOOK_AROUND" @update:model-value="change('on', $event)" />
    </div>

    <template v-if="!on">
      <p data-test="look-around-about" class="m-0 py-3 text-sm text-fg-muted">{{ LOOK_ABOUT }}</p>
    </template>

    <template v-else>
      <div :class="[row, 'items-start']">
        <div class="min-w-48 flex-1">
          <div class="text-sm font-medium text-fg">{{ LOOK_HOW_OFTEN }}</div>
          <p class="m-0 text-xs text-fg-muted">{{ LOOK_PLAN_NOTE }}</p>
        </div>
        <OptionMenu
          :name="LOOK_HOW_OFTEN"
          :text="LOOK_EVERY_LABELS[every]"
          :options="everyOptions"
          :selected="every"
          @select="(value) => value !== every && change('every', value as LookAroundEvery)"
        />
      </div>

      <div :class="row">
        <div class="min-w-32 flex-1 text-sm font-medium text-fg">{{ LOOK_WEEKDAYS }}</div>
        <ToggleSwitch data-test="look-around-weekdays" :model-value="weekdaysOnly" :label="LOOK_WEEKDAYS" @update:model-value="change('weekdaysOnly', $event)" />
      </div>

      <div class="flex flex-col gap-1 border-b border-line py-3">
        <label :for="FOCUS_ID" class="text-sm font-medium text-fg">{{ LOOK_FOCUS }}</label>
        <input
          :id="FOCUS_ID"
          v-model="focusText"
          type="text"
          data-test="look-around-focus"
          autocomplete="off"
          :maxlength="FOCUS_MAX"
          :placeholder="LOOK_FOCUS_PLACEHOLDER"
          class="h-9 w-full rounded-md border border-line-strong bg-elevated px-2.5 text-sm text-fg placeholder:text-fg-subtle focus-visible:outline-2 focus-visible:outline-primary"
          @focus="typing = true"
          @blur="leaveFocus"
          @keydown.enter.prevent="commitFocus"
        />
        <p class="m-0 text-xs text-fg-muted">{{ LOOK_FOCUS_HELP }}</p>
      </div>

      <div v-if="lastLine" class="flex flex-col gap-0.5 border-b border-line py-3">
        <div v-if="lastLine.label" class="text-sm font-medium text-fg">{{ lastLine.label }}</div>
        <p data-test="look-around-last" class="m-0 text-xs text-fg-muted">{{ lastLine.text }}</p>
      </div>

      <p v-if="error" data-test="look-around-error" role="status" class="m-0 pt-3 text-sm text-diff-del-fg">{{ error }}</p>
      <p class="m-0 pt-3 text-xs text-fg-muted">{{ MAESTRO_MUST_RUN }}</p>
      <div class="pt-3">
        <button
          type="button"
          data-test="look-around-now"
          :disabled="looking || paused"
          class="h-9 cursor-pointer rounded-lg border border-line-strong bg-transparent px-3.5 text-sm font-medium text-fg hover:bg-card focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary disabled:cursor-default disabled:opacity-50"
          @click="routines.lookNow(botId)"
        >{{ looking ? LOOKING : LOOK_NOW }}</button>
      </div>
    </template>
  </section>
</template>
