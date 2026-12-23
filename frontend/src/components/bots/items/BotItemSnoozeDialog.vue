<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, useId, watch } from 'vue'
import { formatSnoozeTime } from '../../../bots/itemSnooze'
import { DEFAULT_SNOOZE_MINUTES, snoozeAt, snoozeDayRange, snoozeSlotOn, snoozeSlots } from '../../../bots/itemSnoozePicker'
import { SNOOZE_BACK, SNOOZE_MENU, SNOOZE_PICK_TITLE, SNOOZE_TIME } from '../../../bots/textsItems'
import { SNOOZE_NEXT_MONTH, SNOOZE_PREV_MONTH } from '../../../bots/textsItemsPicker'
import { BTN, BTN_PRIMARY } from '../../ui/buttonStyles'

// "Adiar até": a calendar of the month and the times of a day in steps of 15 minutes, for a wake time the quick choices of
// `BotItemSnoozeMenu` do not cover. It never offers the past or more than 366 days ahead, and it checks again when the person
// confirms: a time that passed while the dialog was open is not sent, the dialog moves to the next open one instead.
// It starts on tomorrow at 9h. The parent mounts it when it opens (`v-if`).

const emit = defineEmits<{ snooze: [at: number]; cancel: [] }>()

const titleId = useId()
const timeId = useId()
const panel = ref<HTMLElement | null>(null)
const now = ref(Date.now())
const range = computed(() => snoozeDayRange(now.value))

function startOf(date: Date): Date {
  return new Date(date.getFullYear(), date.getMonth(), date.getDate())
}
function clamp(date: Date): Date {
  const day = startOf(date)
  return day < range.value.first ? range.value.first : day > range.value.last ? range.value.last : day
}

const tomorrow = new Date(now.value)
tomorrow.setDate(tomorrow.getDate() + 1)
const day = ref(clamp(tomorrow))
const minutes = ref(DEFAULT_SNOOZE_MINUTES)
// The month on show: the first of it.
const month = ref(new Date(day.value.getFullYear(), day.value.getMonth(), 1))

const slots = computed(() => snoozeSlots(day.value, now.value))
// A time that is no longer open on the day rolls forward to the next open one.
const slot = computed(() => snoozeSlotOn(day.value, minutes.value, now.value))
const until = computed(() => (slot.value === null ? null : snoozeAt(day.value, slot.value)))

const key = (date: Date) => `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`
const monthTitle = computed(() => new Intl.DateTimeFormat('pt-BR', { month: 'long', year: 'numeric' }).format(month.value))
const fullDate = new Intl.DateTimeFormat('pt-BR', { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' })
const weekdayShort = new Intl.DateTimeFormat('pt-BR', { weekday: 'short' })
const weekdayLong = new Intl.DateTimeFormat('pt-BR', { weekday: 'long' })
const timeLabel = new Intl.DateTimeFormat('pt-BR', { hour: '2-digit', minute: '2-digit' })

// Weeks start on Sunday, as in a Brazilian calendar.
const headers = Array.from({ length: 7 }, (_, index) => {
  const date = new Date(2026, 0, 4 + index) // 2026-01-04 is a Sunday
  return { short: weekdayShort.format(date).replace('.', ''), long: weekdayLong.format(date) }
})
const weeks = computed(() => {
  const first = month.value
  const start = new Date(first.getFullYear(), first.getMonth(), 1 - first.getDay())
  return Array.from({ length: 6 }, (_, week) => Array.from({ length: 7 }, (_, column) => {
    const date = new Date(start.getFullYear(), start.getMonth(), start.getDate() + week * 7 + column)
    return {
      date,
      key: key(date),
      inMonth: date.getMonth() === first.getMonth(),
      disabled: date < range.value.first || date > range.value.last,
      today: key(date) === key(new Date(now.value)),
    }
  })).filter((row) => row.some((cell) => cell.inMonth))
})
const canPrev = computed(() => new Date(month.value.getFullYear(), month.value.getMonth(), 0) >= range.value.first)
const canNext = computed(() => new Date(month.value.getFullYear(), month.value.getMonth() + 1, 1) <= range.value.last)
// The roving tab stop of the grid: the chosen day when it is on show, else the first day that can be chosen there.
const focusKey = computed(() => {
  const cells = weeks.value.flat().filter((cell) => cell.inMonth && !cell.disabled)
  return (cells.find((cell) => cell.key === key(day.value)) ?? cells[0])?.key
})

function showMonth(delta: number) {
  month.value = new Date(month.value.getFullYear(), month.value.getMonth() + delta, 1)
}
function choose(date: Date) {
  if (date < range.value.first || date > range.value.last) return
  day.value = startOf(date)
  month.value = new Date(date.getFullYear(), date.getMonth(), 1)
}

async function focusDay(date: Date) {
  choose(date)
  await nextTick()
  panel.value?.querySelector<HTMLElement>(`[data-date="${key(date)}"]`)?.focus()
}
function onDayKey(event: KeyboardEvent, date: Date) {
  const steps: Record<string, [number, number, number]> = {
    ArrowLeft: [0, 0, -1], ArrowRight: [0, 0, 1], ArrowUp: [0, 0, -7], ArrowDown: [0, 0, 7], PageUp: [0, -1, 0], PageDown: [0, 1, 0],
  }
  const step = steps[event.key]
  if (!step) return
  event.preventDefault()
  const target = new Date(date.getFullYear(), date.getMonth() + step[1], date.getDate() + step[2])
  // A day the picker refuses is not a stop: the focus stays where it is.
  if (target < range.value.first || target > range.value.last) return
  void focusDay(target)
}

// The hours most people pick, one click away from the list of every quarter of an hour.
const COMMON_HOURS = [9, 14, 18]

function select(value: string) {
  minutes.value = Number(value)
}

// The clock moves on: a day that ended, or a time that passed, rolls to the next open one.
watch(now, () => {
  const clamped = clamp(day.value)
  if (clamped.getTime() === day.value.getTime()) return
  day.value = clamped
  month.value = new Date(clamped.getFullYear(), clamped.getMonth(), 1)
})

function submit() {
  // Read the clock again. If that changed the time on show (the one chosen had just passed), the person sees the new
  // time first instead of getting one they did not read.
  const shown = until.value
  now.value = Date.now()
  const at = until.value
  if (shown === null || at === null || at !== shown || at <= now.value) return
  emit('snooze', at)
}

let timer: ReturnType<typeof setInterval> | undefined
let previous: HTMLElement | null = null
onMounted(async () => {
  previous = document.activeElement instanceof HTMLElement ? document.activeElement : null
  document.addEventListener('keydown', onDocumentKey)
  timer = setInterval(() => { now.value = Date.now() }, 30_000)
  await nextTick()
  panel.value?.querySelector<HTMLElement>(`[data-date="${key(day.value)}"]`)?.focus()
})
onBeforeUnmount(() => {
  document.removeEventListener('keydown', onDocumentKey)
  clearInterval(timer)
  previous?.focus()
})

const TABBABLE = 'button:not([disabled]):not([tabindex="-1"]), select:not([disabled])'
// On the document, not on the panel: a click on the text sends the focus to the body, and Esc and Tab must still work.
function onDocumentKey(event: KeyboardEvent) {
  if (event.key === 'Escape') {
    event.preventDefault()
    emit('cancel')
    return
  }
  if (event.key !== 'Tab' || !panel.value) return
  const items = [...panel.value.querySelectorAll<HTMLElement>(TABBABLE)]
  const first = items[0]
  const last = items[items.length - 1]
  if (!first || !last) return
  const active = document.activeElement
  if (!panel.value.contains(active)) {
    event.preventDefault()
    ;(event.shiftKey ? last : first).focus()
  } else if (event.shiftKey && active === first) {
    event.preventDefault()
    last.focus()
  } else if (!event.shiftKey && active === last) {
    event.preventDefault()
    first.focus()
  }
}
</script>

<template>
  <div class="dialog-overlay" @mousedown.self.prevent>
    <section
      ref="panel"
      role="dialog"
      aria-modal="true"
      :aria-labelledby="titleId"
      class="dialog-panel flex w-full max-w-[360px] flex-col gap-3.5 p-5"
    >
      <h2 :id="titleId" class="m-0 text-[1.0625rem] font-semibold tracking-[-0.015em]">{{ SNOOZE_PICK_TITLE }}</h2>
      <form class="flex flex-col gap-3" @submit.prevent="submit">
        <div class="flex items-center justify-between gap-2">
          <button
            type="button"
            data-test="snooze-prev-month"
            :aria-label="SNOOZE_PREV_MONTH"
            :disabled="!canPrev"
            class="inline-flex size-9 cursor-pointer items-center justify-center rounded-lg border-0 bg-transparent p-0 pointer-coarse:size-11 text-fg-muted hover:bg-card hover:text-fg focus-visible:outline-2 focus-visible:outline-primary disabled:cursor-default disabled:opacity-40 disabled:hover:bg-transparent"
            @click="showMonth(-1)"
          >
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m15 5-7 7 7 7" /></svg>
          </button>
          <p data-test="snooze-month" aria-live="polite" class="m-0 text-sm font-medium capitalize">{{ monthTitle }}</p>
          <button
            type="button"
            data-test="snooze-next-month"
            :aria-label="SNOOZE_NEXT_MONTH"
            :disabled="!canNext"
            class="inline-flex size-9 cursor-pointer items-center justify-center rounded-lg border-0 bg-transparent p-0 pointer-coarse:size-11 text-fg-muted hover:bg-card hover:text-fg focus-visible:outline-2 focus-visible:outline-primary disabled:cursor-default disabled:opacity-40 disabled:hover:bg-transparent"
            @click="showMonth(1)"
          >
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m9 5 7 7-7 7" /></svg>
          </button>
        </div>
        <table role="grid" :aria-label="monthTitle" class="w-full table-fixed border-collapse text-center text-sm">
          <thead>
            <tr>
              <th v-for="header in headers" :key="header.long" scope="col" :abbr="header.long" class="pb-1 text-xs font-normal text-fg-subtle capitalize">{{ header.short }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(week, index) in weeks" :key="index">
              <td v-for="cell in week" :key="cell.key" role="gridcell" class="p-0.5">
                <button
                  v-if="cell.inMonth"
                  type="button"
                  data-test="snooze-day"
                  :data-date="cell.key"
                  :aria-label="fullDate.format(cell.date)"
                  :aria-pressed="cell.key === key(day)"
                  :aria-current="cell.today ? 'date' : undefined"
                  :disabled="cell.disabled"
                  :tabindex="cell.key === focusKey ? 0 : -1"
                  class="h-9 w-full cursor-pointer rounded-lg border-0 p-0 pointer-coarse:h-11 text-sm tabular-nums focus-visible:outline-2 focus-visible:outline-primary disabled:cursor-default disabled:opacity-40 disabled:hover:bg-transparent"
                  :class="cell.key === key(day)
                    ? 'bg-primary font-semibold text-primary-fg hover:bg-primary-soft'
                    : ['bg-transparent text-fg hover:bg-card', cell.today ? 'font-semibold underline underline-offset-4' : '']"
                  @click="choose(cell.date)"
                  @keydown="onDayKey($event, cell.date)"
                >{{ cell.date.getDate() }}</button>
              </td>
            </tr>
          </tbody>
        </table>
        <div class="flex flex-wrap items-center gap-2">
          <label :id="timeId" :for="`${timeId}-select`" class="mr-auto text-sm font-medium">{{ SNOOZE_TIME }}</label>
          <select
            :id="`${timeId}-select`"
            :aria-label="SNOOZE_TIME"
            :disabled="slots.length === 0"
            class="h-9 w-28 cursor-pointer rounded-lg border border-line-strong bg-card px-2 text-sm pointer-coarse:h-11 tabular-nums text-fg focus-visible:outline-2 focus-visible:outline-primary"
            @change="select(($event.target as HTMLSelectElement).value)"
          >
            <option v-for="option in slots" :key="option" :value="String(option)" :selected="option === slot">{{ timeLabel.format(snoozeAt(day, option)) }}</option>
          </select>
          <button
            v-for="hour in COMMON_HOURS"
            :key="hour"
            type="button"
            data-test="snooze-hour"
            :data-hour="hour"
            :aria-pressed="slot === hour * 60"
            :disabled="!slots.includes(hour * 60)"
            class="h-9 cursor-pointer rounded-lg border bg-transparent px-2.5 text-sm tabular-nums hover:bg-card focus-visible:outline-2 focus-visible:outline-primary disabled:cursor-default disabled:opacity-40 disabled:hover:bg-transparent pointer-coarse:h-11"
            :class="slot === hour * 60 ? 'border-primary text-fg' : 'border-line-strong text-fg-muted'"
            @click="minutes = hour * 60"
          >{{ hour }}h</button>
        </div>
        <div class="flex flex-wrap items-center justify-between gap-2 max-sm:flex-col max-sm:items-stretch">
          <span data-test="snooze-summary" class="text-sm text-fg-muted tabular-nums">{{ until === null ? '' : formatSnoozeTime(until, now) }}</span>
          <div class="dialog-actions flex gap-2">
            <button
              type="button"
              data-test="snooze-back"
              :class="BTN"
              @click="emit('cancel')"
            >{{ SNOOZE_BACK }}</button>
            <button
              type="submit"
              data-test="snooze-confirm"
              :disabled="until === null"
              :class="BTN_PRIMARY"
            >{{ SNOOZE_MENU }}</button>
          </div>
        </div>
      </form>
    </section>
  </div>
</template>
