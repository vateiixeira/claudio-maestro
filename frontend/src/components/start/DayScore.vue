<script setup lang="ts">
import { computed, ref } from 'vue'
import { RouterLink } from 'vue-router'
import BotAvatar from '../bots/BotAvatar.vue'
import DisplayStateIcon from '../DisplayStateIcon.vue'
import ProjectMark from '../ui/ProjectMark.vue'
import { sessionRoute } from '../../bots/routes'
import { waitingReason } from '../../conversationList'
import { dayScore, placeOf, type ScoreLine } from '../../dayScore'
import { formatTime } from '../../deliveries'
import { useProjectsStore } from '../../stores/projects'
import { sessionTitle } from '../../sessionTitle'
import type { Delivery, Session } from '../../types/api'
import { isFailedRound } from '../../conversation/needsYou'

// The day as a score: the clock on top, one line per conversation, a note where something was delivered. The right end of
// the clock is now, so what runs reaches it and what waits for you is held there by the fermata.
const props = defineProps<{ sessions: Session[]; deliveries: Delivery[]; now: number }>()
const projects = useProjectsStore()

const SHOWN = 8
const all = ref(false)
const score = computed(() => dayScore(props.sessions, props.deliveries, props.now))
const lines = computed(() => (all.value ? score.value.lines : score.value.lines.slice(0, SHOWN)))
const hidden = computed(() => score.value.lines.length - SHOWN)
const x = (at: number) => `${placeOf(score.value, at)}%`
// The last hour is not written when "agora" would sit on top of it; the narrower the clock, the sooner that is.
const hours = computed(() => score.value.ticks.filter((t) => placeOf(score.value, t) < 93))
// Every other hour goes away on a clock too narrow for all: a label and its gap take 50 px.
const NARROW = [[256, '@max-3xs:hidden'], [320, '@max-xs:hidden'], [384, '@max-sm:hidden'], [512, '@max-lg:hidden'], [672, '@max-2xl:hidden']] as const
const everyOther = computed(() => {
  const ticks = score.value.ticks
  if (ticks.length < 2) return ''
  const room = 5000 / (placeOf(score.value, ticks[1]!) - placeOf(score.value, ticks[0]!))
  return NARROW.find(([width]) => width >= room)?.[1] ?? ''
})
function crowded(t: number): string {
  const nearNow = placeOf(score.value, t) > 88 ? '@max-3xl:hidden' : placeOf(score.value, t) > 81 ? '@max-lg:hidden' : ''
  return nearNow || (score.value.ticks.indexOf(t) % 2 ? everyOther.value : '')
}

function state(line: ScoreLine): string {
  if (line.kind === 'needs-you') return waitingReason(line.session) ?? 'Espera você'
  if (line.kind === 'working') return line.session.display_state === 'background' ? 'Em segundo plano' : 'Rodando'
  return formatTime(line.to)
}
function describe(line: ScoreLine): string {
  const parts = [line.from === null ? 'Aberta antes de hoje' : `Aberta às ${formatTime(line.from)}`, `última atividade às ${formatTime(line.to)}`]
  if (line.notes.length) parts.push(`${line.notes.length === 1 ? 'entrega' : 'entregas'} às ${line.notes.map(formatTime).join(', ')}`)
  return parts.join(', ')
}
const color = (s: Session) => s.bot?.color ?? projects.byId(s.project_id)?.color ?? 'var(--color-fg-subtle)'
</script>

<template>
  <section v-if="score.lines.length" data-test="day-score" aria-labelledby="day-score-title" class="min-w-0">
    <div class="score-grid pb-1">
      <h2 id="day-score-title" class="m-0 text-base font-semibold">Pauta de hoje</h2>
      <div class="@container relative h-5 self-end text-xs text-fg-subtle tabular-nums" aria-hidden="true">
        <span v-for="t in hours" :key="t" class="absolute top-0" :class="[placeOf(score, t) > 0 ? '-translate-x-1/2' : '', crowded(t)]" :style="{ left: x(t) }">{{ formatTime(t) }}</span>
        <span class="absolute top-0 right-0 font-medium text-fg">agora</span>
      </div>
    </div>
    <ul class="m-0 list-none border-b border-line p-0">
      <li v-for="line in lines" :key="line.session.session_id">
        <RouterLink
          :to="sessionRoute(line.session)"
          data-test="score-line"
          :data-kind="line.kind"
          :title="describe(line)"
          class="score-grid group min-h-10 items-center border-t border-line text-fg no-underline hover:bg-panel focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-primary"
        >
          <span class="flex min-w-0 items-center gap-2.5">
            <BotAvatar v-if="line.session.bot" :bot="line.session.bot" :size="20" decorative />
            <ProjectMark v-else :project-id="line.session.project_id" :size="20" />
            <span class="min-w-0 truncate text-sm" :class="line.kind === 'rest' ? 'text-fg-muted group-hover:text-fg' : 'font-medium'">{{ sessionTitle(line.session) }}</span>
            <span class="sr-only">{{ describe(line) }}</span>
          </span>
          <span class="relative h-6" aria-hidden="true">
            <span v-for="t in score.ticks" :key="t" class="absolute inset-y-[-8px] w-px bg-line/70" :style="{ left: x(t) }" />
            <span class="absolute inset-x-0 top-1/2 h-px bg-line-strong/60" />
            <span
              class="absolute top-1/2 h-[5px] -translate-y-1/2 rounded-full"
              :class="line.from === null ? 'score-before' : ''"
              :style="{ left: x(line.from ?? score.start), width: `max(5px, calc(${x(line.to)} - ${x(line.from ?? score.start)}))`, '--line': color(line.session) }"
            />
            <span v-for="note in line.notes" :key="note" data-test="score-note" class="absolute top-1/2 h-[11px] w-[14px] -translate-x-1/2 -translate-y-1/2 -rotate-[24deg] rounded-[50%] border-2 border-surface bg-fg" :style="{ left: x(note) }" />
          </span>
          <span class="flex min-w-0 items-center justify-end gap-1.5 text-xs tabular-nums" :class="line.kind === 'needs-you' ? 'font-medium text-secondary-soft' : line.kind === 'working' ? 'text-ok-soft' : 'text-fg-subtle'">
            <span class="truncate">{{ state(line) }}</span>
            <DisplayStateIcon :display="line.session.display_state" :quiet="line.kind === 'rest'" :failed="isFailedRound(line.session)" :size="14" />
          </span>
        </RouterLink>
      </li>
    </ul>
    <p class="m-0 flex flex-wrap items-center gap-x-4 gap-y-1 pt-2 text-xs text-fg-subtle">
      <button v-if="hidden > 0" type="button" data-test="score-all" class="min-h-8 cursor-pointer rounded-md border-0 bg-transparent p-0 text-[0.8125rem] text-fg-muted underline decoration-line-strong underline-offset-4 hover:text-fg pointer-coarse:min-h-11" @click="all = !all">{{ all ? 'Mostrar menos' : `Mostrar mais ${hidden}` }}</button>
      <span class="flex items-center gap-1.5"><span class="h-[9px] w-3 -rotate-[24deg] rounded-[50%] bg-fg" aria-hidden="true" />entrega</span>
      <span class="flex items-center gap-1.5"><span class="score-before h-[5px] w-7 rounded-full" style="--line: var(--color-fg-subtle)" aria-hidden="true" />conversa aberta antes de hoje</span>
    </p>
  </section>
</template>

<style scoped>
.score-grid { display: grid; grid-template-columns: minmax(0, 17rem) minmax(0, 1fr) 9rem; column-gap: 1.25rem; }
@media (min-width: 1400px) { .score-grid { grid-template-columns: minmax(0, 21rem) minmax(0, 1fr) 9rem; } }
.score-grid [style*='--line'] { background: var(--line); }
/* It comes from before today: the line fades in from the left edge instead of starting somewhere. */
.score-before, .score-grid .score-before { background: linear-gradient(to right, transparent, var(--line) 85%); }
@media (max-width: 767px) {
  .score-grid { grid-template-columns: minmax(0, 1fr) auto; row-gap: 0; padding-block: 6px; }
  .score-grid > :nth-child(2) { grid-column: 1 / -1; grid-row: 2; }
}
</style>
