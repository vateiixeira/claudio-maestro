<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import KindMark from '../ui/KindMark.vue'
import { clockTime, clockTimeSeconds } from '../../conversation/days'
import type { Score, ScoreNote } from '../../conversation/score'
import { formatRunningTime } from '../../format'
import { WORK } from '../../identity'

// The score of a turn. Each kind of work is a line; each step a note at the time it began, as long as it lasted. Touching a
// note writes what it did and leads to the step. `compact`: all in one thin line, for a turn that is no longer the last.
const props = defineProps<{ score: Score; compact?: boolean; /** Whether a step arrived while the conversation was open. */ isLive?: (id: string) => boolean }>()
const emit = defineEmits<{ open: [id: string] }>()

const span = computed(() => Math.max(1, props.score.end - props.score.start))
const left = (note: ScoreNote) => ((note.at - props.score.start) / span.value) * 100
const width = (note: ScoreNote) => ((note.end - note.at) / span.value) * 100
const place = (note: ScoreNote) => ({ left: `min(${left(note)}%, calc(100% - 7px))`, width: `max(7px, calc(${width(note)}% - 2px))`, '--note': WORK[note.work].color })

const STATUS: Partial<Record<ScoreNote['status'], string>> = { error: 'falhou', running: 'rodando', waiting: 'espera você', stopped: 'interrompido', idle: 'sem resultado' }
const length = (note: ScoreNote) => (note.end - note.at >= 1 ? formatRunningTime(note.end - note.at) : '')
const describe = (note: ScoreNote) => [WORK[note.work].name, clockTimeSeconds(note.at), length(note), STATUS[note.status], note.text].filter(Boolean).join(', ')

const selected = ref<string | null>(null)
const current = computed(() => props.score.notes.find((n) => n.id === selected.value) ?? null)
watch(() => props.score.notes.length, () => { if (selected.value && !current.value) selected.value = null })
const tabStop = computed(() => selected.value ?? props.score.notes.at(-1)?.id)

const root = ref<HTMLElement | null>(null)
function onKey(event: KeyboardEvent, id: string) {
  const step = event.key === 'ArrowRight' ? 1 : event.key === 'ArrowLeft' ? -1 : 0
  if (!step) return
  event.preventDefault()
  const next = props.score.notes[props.score.notes.findIndex((n) => n.id === id) + step]
  if (!next) return
  selected.value = next.id
  void nextTick(() => [...(root.value?.querySelectorAll<HTMLElement>('[data-note]') ?? [])].find((el) => el.dataset.note === next.id)?.focus())
}
// A finger does not hit a note of 7 px: the touch goes to the nearest one of the line.
function pick(event: MouseEvent, notes: ScoreNote[]) {
  const box = (event.currentTarget as HTMLElement).getBoundingClientRect()
  if (!box.width) return
  const at = props.score.start + ((event.clientX - box.left) / box.width) * span.value
  const distance = (n: ScoreNote) => (at < n.at ? n.at - at : at > n.end ? at - n.end : 0)
  selected.value = notes.reduce((best, n) => (distance(n) < distance(best) ? n : best)).id
}
const label = computed(() => `Passos do pedido, das ${clockTime(props.score.start)} às ${clockTime(props.score.end)}: ${props.score.lanes.map((l) => `${l.notes.length} de ${WORK[l.work].name.toLowerCase()}`).join(', ')}`)
</script>

<template>
  <span v-if="compact" data-test="turn-score-compact" role="img" :aria-label="label" class="score-line relative block h-4 min-w-0">
    <span v-for="note in score.notes" :key="note.id" class="note note-thin" :data-status="note.status" :style="place(note)" />
  </span>
  <div v-else ref="root" data-test="turn-score" role="group" :aria-label="label" class="min-w-0">
    <div v-for="lane in score.lanes" :key="lane.work" data-test="score-lane" :data-work="lane.work" class="grid grid-cols-[7.5rem_minmax(0,1fr)] items-center gap-3 max-sm:grid-cols-[6.25rem_minmax(0,1fr)] max-sm:gap-2">
      <span class="flex min-w-0 items-center gap-2 text-[0.8125rem] text-fg-muted"><KindMark :identity="WORK[lane.work]" :size="18" /><span class="truncate">{{ WORK[lane.work].name }}</span></span>
      <div class="score-line relative h-7 cursor-pointer pointer-coarse:h-9" @click="pick($event, lane.notes)">
        <button
          v-for="note in lane.notes"
          :key="note.id"
          type="button"
          data-test="score-note"
          :data-note="note.id"
          :data-status="note.status"
          :aria-label="describe(note)"
          :aria-pressed="selected === note.id"
          :tabindex="note.id === tabStop ? 0 : -1"
          class="note"
          :class="{ 'animate-pop': isLive?.(note.id) }"
          :style="place(note)"
          @click.stop="selected = selected === note.id ? null : note.id"
          @keydown="onKey($event, note.id)"
        />
      </div>
    </div>
    <div class="grid grid-cols-[7.5rem_minmax(0,1fr)] gap-3 text-xs text-fg-subtle tabular-nums max-sm:grid-cols-[6.25rem_minmax(0,1fr)] max-sm:gap-2">
      <span aria-hidden="true" />
      <span class="flex justify-between"><span>{{ clockTime(score.start) }}</span><span>{{ clockTime(score.end) }}</span></span>
    </div>
    <div v-if="current" data-test="score-detail" class="mt-2 flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1 border-l-2 py-1 pl-3 text-[0.8125rem]" :style="{ borderColor: WORK[current.work].color }">
      <span class="font-medium">{{ WORK[current.work].name }}</span>
      <span class="text-fg-muted tabular-nums">{{ clockTimeSeconds(current.at) }}<template v-if="length(current)">, {{ length(current) }}</template></span>
      <span v-if="STATUS[current.status]" :class="current.status === 'error' ? 'text-diff-del-fg' : current.status === 'waiting' ? 'text-secondary-soft' : 'text-fg-muted'">{{ STATUS[current.status] }}</span>
      <span class="min-w-0 basis-64 grow truncate" :class="{ 'font-mono text-xs': current.mono }" :title="current.text">{{ current.text }}</span>
      <button type="button" data-test="score-open" class="h-8 shrink-0 cursor-pointer rounded-md border-0 bg-transparent px-2 font-medium text-primary underline decoration-line-strong underline-offset-4 hover:decoration-primary focus-visible:outline-2 focus-visible:outline-primary pointer-coarse:h-11" @click="emit('open', current.id)">Abrir passo</button>
    </div>
  </div>
</template>

<style scoped>
/* The line of the staff; the notes sit on it. */
.score-line::before { content: ''; position: absolute; inset: 50% 0 auto; height: 1px; background: var(--color-line); }
.note { position: absolute; top: 50%; height: 12px; margin-top: -6px; padding: 0; border: 0; border-radius: 3px; background: var(--note); cursor: pointer; }
.note-thin { height: 6px; margin-top: -3px; border-radius: 2px; }
.note:not(.note-thin):hover, .note[aria-pressed='true'] { height: 18px; margin-top: -9px; }
.note[aria-pressed='true'] { box-shadow: 0 0 0 2px var(--color-surface), 0 0 0 3px var(--color-fg); z-index: 1; }
.note:focus-visible { outline: 2px solid var(--color-primary); outline-offset: 2px; z-index: 1; }
/* The states win over the kind, and differ in shape too: a failure is a tall bar, what still runs has an open end. */
.note[data-status='error'] { background: var(--color-diff-del-fg); height: 20px; margin-top: -10px; }
.note-thin[data-status='error'] { height: 14px; margin-top: -7px; }
.note[data-status='running'] { background: linear-gradient(90deg, var(--color-ok) 70%, transparent); }
.note[data-status='waiting'] { background: var(--color-secondary); }
.note[data-status='stopped'], .note[data-status='idle'] { background: transparent; box-shadow: inset 0 0 0 1.5px var(--note); }
</style>
