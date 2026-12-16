<script setup lang="ts">
import { computed } from 'vue'
import {
  CADENCE_CRON, CADENCE_CUSTOM, CADENCE_DAILY, CADENCE_HOURLY, CADENCE_ON_EVENTS, CADENCE_ONLY_EVENTS, CADENCE_WEEKDAYS, CADENCE_WEEKLY,
  CRON_ENTER, CRON_FIELDS, CRON_INVALID, CRON_LABEL, CRON_VALID, EDITOR_CADENCE, EDITOR_DAY, EDITOR_MINUTE, EDITOR_TIME, WEEKDAYS,
} from '../../../automations/textsEditor'
import { cronState, type Cadence, type EditorSchedule } from '../../../automations/schedule'
import OptionMenu, { type MenuOption } from '../../session/OptionMenu.vue'

// The "Quando" of the editor: the cadence and the fields it needs. "Quando algo acontecer…" does not change the schedule:
// it asks the editor to leave for the chat of the bot (`events`).

const props = defineProps<{ modelValue: EditorSchedule; isBot: boolean; hasEvents: boolean }>()
const emit = defineEmits<{ 'update:modelValue': [value: EditorSchedule]; events: [] }>()

const ON_EVENTS = 'on-events'
const LABELS: Record<Cadence, string> = {
  hourly: CADENCE_HOURLY, daily: CADENCE_DAILY, weekdays: CADENCE_WEEKDAYS, weekly: CADENCE_WEEKLY, cron: CADENCE_CRON, custom: CADENCE_CUSTOM, none: CADENCE_ONLY_EVENTS,
}

const options = computed<MenuOption[]>(() => [
  ...(['hourly', 'daily', 'weekdays', 'weekly', 'cron'] as const).map((value) => ({ value, label: LABELS[value] })),
  // Only while it is the one in use: a saved rule the editor cannot draw is shown, never offered.
  ...(props.modelValue.cadence === 'custom' ? [{ value: 'custom', label: CADENCE_CUSTOM }] : []),
  ...(props.isBot && props.hasEvents ? [{ value: 'none', label: CADENCE_ONLY_EVENTS }] : []),
  ...(props.isBot ? [{ value: ON_EVENTS, label: CADENCE_ON_EVENTS }] : []),
])
const dayOptions = WEEKDAYS.map((label, index) => ({ value: String(index), label }))

function update(changes: Partial<EditorSchedule>): void {
  emit('update:modelValue', { ...props.modelValue, ...changes })
}

function pick(value: string): void {
  if (value === ON_EVENTS) emit('events')
  else if (value === 'custom') return
  // A rule that is not a cron (an RRULE) does not start the cron field.
  else update({ cadence: value as Cadence, ...(value === 'cron' && props.modelValue.cadence === 'custom' ? { cron: '' } : {}) })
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
const FIELD = 'h-9 w-full rounded-md border border-line-strong bg-elevated px-2.5 text-sm text-fg focus-visible:outline-2 focus-visible:outline-primary'
const LABEL = 'text-xs text-fg-subtle'
</script>

<template>
  <div class="flex flex-col gap-2.5" data-test="editor-schedule">
    <div class="flex flex-col gap-1">
      <span :class="LABEL">{{ EDITOR_CADENCE }}</span>
      <OptionMenu
        data-test="editor-cadence"
        class="[&_button[aria-haspopup]]:w-full [&_button[aria-haspopup]]:justify-between"
        :name="EDITOR_CADENCE"
        :text="LABELS[modelValue.cadence]"
        :options="options"
        :selected="modelValue.cadence"
        @select="pick"
      />
    </div>

    <label v-if="modelValue.cadence === 'hourly'" class="flex flex-col gap-1">
      <span :class="LABEL">{{ EDITOR_MINUTE }}</span>
      <input type="number" min="0" max="59" step="1" data-test="editor-minute" :value="modelValue.minute" :class="FIELD" @input="setMinute" />
    </label>

    <div v-if="modelValue.cadence === 'weekly'" class="flex flex-col gap-1">
      <span :class="LABEL">{{ EDITOR_DAY }}</span>
      <OptionMenu
        data-test="editor-day"
        class="[&_button[aria-haspopup]]:w-full [&_button[aria-haspopup]]:justify-between"
        :name="EDITOR_DAY"
        :text="WEEKDAYS[modelValue.day] ?? ''"
        :options="dayOptions"
        :selected="String(modelValue.day)"
        @select="(value) => update({ day: Number(value) })"
      />
    </div>

    <label v-if="modelValue.cadence === 'daily' || modelValue.cadence === 'weekdays' || modelValue.cadence === 'weekly'" class="flex flex-col gap-1">
      <span :class="LABEL">{{ EDITOR_TIME }}</span>
      <input type="time" step="60" data-test="editor-time" :value="modelValue.time" :class="FIELD" @input="setTime" />
    </label>

    <code v-if="modelValue.cadence === 'custom'" data-test="editor-custom-rule" class="block rounded-md border border-line bg-elevated px-2.5 py-1.5 font-mono text-xs break-all text-fg-muted">{{ modelValue.cron }}</code>

    <div v-if="modelValue.cadence === 'cron'" class="flex flex-col gap-1">
      <label :class="LABEL" for="automation-cron">{{ CRON_LABEL }}</label>
      <input
        id="automation-cron"
        type="text"
        data-test="editor-cron"
        :value="modelValue.cron"
        placeholder="*/15 9-18 * * 1-5"
        autocomplete="off"
        spellcheck="false"
        :aria-invalid="cron === 'invalid'"
        class="font-mono"
        :class="FIELD"
        @input="update({ cron: ($event.target as HTMLInputElement).value })"
      />
      <ul data-test="editor-cron-fields" class="m-0 grid list-none grid-cols-5 gap-1 p-0 text-center font-mono text-[0.625rem] text-fg-subtle" aria-hidden="true">
        <li v-for="field in CRON_FIELDS" :key="field">{{ field }}</li>
      </ul>
      <span data-test="editor-cron-status" role="status" class="text-xs" :class="cron === 'invalid' ? 'text-diff-del-fg' : cron === 'ok' ? 'text-primary' : 'text-fg-subtle'">{{ cronText }}</span>
    </div>
  </div>
</template>
