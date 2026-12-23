<script setup lang="ts">
import { computed } from 'vue'
import {
  CADENCE_CRON, CADENCE_CUSTOM, CADENCE_DAILY, CADENCE_HOURLY, CADENCE_ON_EVENTS, CADENCE_ONLY_EVENTS, CADENCE_WEEKDAYS, CADENCE_WEEKLY,
  CRON_ENTER, CRON_FIELDS, CRON_INVALID, CRON_LABEL, CRON_VALID, EDITOR_CADENCE, EDITOR_DAY, EDITOR_MINUTE, EDITOR_TIME, WEEKDAYS,
} from '../../../automations/textsEditor'
import { cronState, type Cadence, type EditorSchedule } from '../../../automations/schedule'
import OptionMenu from '../../session/OptionMenu.vue'
import { BTN_QUIET } from '../../ui/buttonStyles'
import ChoiceList, { type Choice } from '../../ui/ChoiceList.vue'
import TextField from '../../ui/TextField.vue'

// The "Quando" of the editor: the cadences, all on the screen, and the fields the one in use needs. "Quando algo acontecer…" is
// not one of them, so the arrows never reach it: it asks the editor to leave for the chat of the bot (`events`).

const props = defineProps<{ modelValue: EditorSchedule; isBot: boolean; hasEvents: boolean }>()
const emit = defineEmits<{ 'update:modelValue': [value: EditorSchedule]; events: [] }>()

const LABELS: Record<Cadence, string> = {
  hourly: CADENCE_HOURLY, daily: CADENCE_DAILY, weekdays: CADENCE_WEEKDAYS, weekly: CADENCE_WEEKLY, cron: CADENCE_CRON, custom: CADENCE_CUSTOM, none: CADENCE_ONLY_EVENTS,
}

const options = computed<Choice<Cadence>[]>(() => [
  ...(['hourly', 'daily', 'weekdays', 'weekly', 'cron'] as const).map((value) => ({ value, label: LABELS[value] })),
  // Only while it is the one in use: a saved rule the editor cannot draw is shown, never offered.
  ...(props.modelValue.cadence === 'custom' ? [{ value: 'custom' as const, label: CADENCE_CUSTOM }] : []),
  ...(props.isBot && props.hasEvents ? [{ value: 'none' as const, label: CADENCE_ONLY_EVENTS }] : []),
])
const dayOptions = WEEKDAYS.map((label, index) => ({ value: String(index), label }))

function update(changes: Partial<EditorSchedule>): void {
  emit('update:modelValue', { ...props.modelValue, ...changes })
}

function pick(value: Cadence): void {
  // A rule that is not a cron (an RRULE) does not start the cron field.
  update({ cadence: value, ...(value === 'cron' && props.modelValue.cadence === 'custom' ? { cron: '' } : {}) })
}

function setMinute(event: Event): void {
  const value = Number((event.target as HTMLInputElement).value)
  if (Number.isInteger(value) && value >= 0 && value <= 59) update({ minute: value })
}

// A time that is not complete yet (the field is empty while it is typed) leaves the last good one.
function setTime(event: Event): void {
  const value = (event.target as HTMLInputElement).value
  if (/^\d{2}:\d{2}$/.test(value)) update({ time: value })
}

const cron = computed(() => cronState(props.modelValue.cron))
const cronText = computed(() => ({ empty: CRON_ENTER, invalid: CRON_INVALID, ok: CRON_VALID })[cron.value])
const LABEL = 'text-sm font-medium text-fg'
</script>

<template>
  <div class="flex flex-col gap-4" data-test="editor-schedule">
    <ChoiceList data-test="editor-cadence" test="editor-cadence-option" :model-value="modelValue.cadence" :label="EDITOR_CADENCE" :options="options" @update:model-value="pick" />

    <div v-if="modelValue.cadence !== 'none' && modelValue.cadence !== 'cron' && modelValue.cadence !== 'custom'" class="flex flex-wrap items-end gap-4">
      <label v-if="modelValue.cadence === 'hourly'" class="flex w-32 flex-col gap-1.5">
        <span :class="LABEL">{{ EDITOR_MINUTE }}</span>
        <input type="number" min="0" max="59" step="1" data-test="editor-minute" :value="modelValue.minute" class="field h-10 text-sm tabular-nums" @input="setMinute" />
      </label>
      <div v-if="modelValue.cadence === 'weekly'" class="flex w-44 flex-col gap-1.5">
        <span :class="LABEL">{{ EDITOR_DAY }}</span>
        <OptionMenu
          data-test="editor-day"
          class="[&_button[aria-haspopup]]:h-10 [&_button[aria-haspopup]]:w-full [&_button[aria-haspopup]]:justify-between"
          :name="EDITOR_DAY"
          :text="WEEKDAYS[modelValue.day] ?? ''"
          :options="dayOptions"
          :selected="String(modelValue.day)"
          @select="(value) => update({ day: Number(value) })"
        />
      </div>
      <label v-if="modelValue.cadence !== 'hourly'" class="flex w-32 flex-col gap-1.5">
        <span :class="LABEL">{{ EDITOR_TIME }}</span>
        <input type="time" step="60" data-test="editor-time" :value="modelValue.time" class="field h-10 text-sm tabular-nums" @input="setTime" />
      </label>
    </div>

    <code v-if="modelValue.cadence === 'custom'" data-test="editor-custom-rule" class="block rounded-lg bg-panel px-3 py-2 font-mono text-[0.8125rem] break-all text-fg-muted">{{ modelValue.cron }}</code>

    <TextField v-if="modelValue.cadence === 'cron'" :model-value="modelValue.cron" :label="CRON_LABEL" mono test="editor-cron" placeholder="*/15 9-18 * * 1-5" class="max-w-md" @update:model-value="(value) => update({ cron: value })">
      <ul data-test="editor-cron-fields" class="m-0 grid list-none grid-cols-5 gap-1 p-0 text-xs text-fg-muted" aria-hidden="true">
        <li v-for="field in CRON_FIELDS" :key="field">{{ field }}</li>
      </ul>
      <span data-test="editor-cron-status" role="status" class="text-[0.8125rem]" :class="cron === 'invalid' ? 'text-diff-del-fg' : cron === 'ok' ? 'text-ok' : 'text-fg-muted'">{{ cronText }}</span>
    </TextField>

    <button v-if="isBot" type="button" data-test="editor-on-events" :class="`${BTN_QUIET} -ml-2.5 w-fit`" @click="emit('events')">{{ CADENCE_ON_EVENTS }}</button>
  </div>
</template>
