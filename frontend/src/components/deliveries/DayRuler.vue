<script setup lang="ts">
import { computed, ref } from 'vue'
import ProjectMark from '../ui/ProjectMark.vue'
import { LINK } from '../ui/buttonStyles'
import { deliveryTitle, formatTime, projectCounts, rulerLayout } from '../../deliveries'
import { useProjectsStore } from '../../stores/projects'
import type { Delivery } from '../../types/api'

// The day as a score: the hours on top and one line per project, with a note for each record at the time it finished.
// The name of a line filters the page by that project (`project`, null for all), and a note goes to its record. With a
// project picked the other lines stay, faded, so the shape of the day does not change under the pointer.
const props = defineProps<{ deliveries: Delivery[]; project: string | null }>()
const emit = defineEmits<{ select: [id: number]; pick: [project: string | null] }>()

const projects = useProjectsStore()
const MAX_LINES = 6
const all = ref(false)
const counts = computed(() => projectCounts(props.deliveries))
const shownCounts = computed(() =>
  all.value ? counts.value : counts.value.filter((c, i) => i < MAX_LINES || c.project === props.project),
)
const hidden = computed(() => counts.value.length - shownCounts.value.length)

const range = computed(() => rulerLayout(props.deliveries))
const lines = computed(() => shownCounts.value.map((c) => {
  const own = props.deliveries.filter((d) => d.project_name === c.project)
  const byId = new Map(own.map((d) => [d.id, d]))
  const color = c.projectId == null ? undefined : projects.byId(c.projectId)?.color
  return {
    ...c,
    color,
    faded: props.project !== null && props.project !== c.project,
    // Every line is measured on the hours of the whole day, so the notes line up from one to the next.
    notes: rulerLayout(own, props.deliveries).marks.map((m) => {
      const d = byId.get(m.id)!
      return { ...m, label: `${formatTime(d.finished_at)} ${deliveryTitle(d)}` }
    }),
  }
}))

const MAX_LABELS = 12
const hours = computed(() => {
  const { startHour, endHour } = range.value
  const span = endHour - startHour
  const step = Math.max(1, Math.ceil(span / MAX_LABELS))
  const list: { hour: number; left: number }[] = []
  for (let h = startHour; h <= endHour; h += step) list.push({ hour: h, left: ((h - startHour) / span) * 100 })
  return list
})
// A narrow line has room for half of the hours.
const crowded = computed(() => hours.value.length > 6)
const labelAlign = (left: number) => (left <= 0 ? '' : left >= 100 ? '-translate-x-full' : '-translate-x-1/2')

// Close notes leave the line, first above it and then below.
const OFFSET = [0, -10, 10]
const noteStyle = (color: string | undefined, left: number, row: number) => ({
  left: `${left}%`,
  top: `calc(50% + ${OFFSET[row] ?? 0}px)`,
  ...(color ? { backgroundColor: color } : {}),
})
const NOTE = 'absolute h-[9px] w-3 -translate-x-1/2 -translate-y-1/2 -rotate-[24deg] rounded-[50%]'
const NAME = 'flex min-h-9 min-w-0 cursor-pointer items-center gap-2 border-0 bg-transparent px-2 text-left text-[0.8125rem] text-fg-muted hover:bg-card hover:text-fg aria-pressed:bg-card aria-pressed:font-medium aria-pressed:text-fg aria-pressed:shadow-[inset_2px_0_0_var(--color-primary)] focus-visible:-outline-offset-2! pointer-coarse:min-h-11'
const LINE = 'grid grid-cols-[8.5rem_minmax(0,1fr)] gap-x-3 border-b border-line @2xl:grid-cols-[15rem_minmax(0,1fr)] @2xl:gap-x-5'
</script>

<template>
  <div class="@container">
    <div data-test="day-ruler" role="group" aria-label="Entregas ao longo do dia, por projeto">
      <div :class="[LINE, 'border-line-strong!']">
        <button type="button" data-test="delivery-filter" data-project="" :aria-pressed="project === null ? 'true' : 'false'" :class="NAME" @click="emit('pick', null)">
          <span class="min-w-0 grow truncate">Todos</span>
          <span data-test="filter-chip-count" class="text-xs text-fg-subtle tabular-nums">{{ deliveries.length }}</span>
        </button>
        <div class="relative mr-3 text-xs text-fg-subtle tabular-nums" aria-hidden="true">
          <span
            v-for="(h, i) in hours"
            :key="h.hour"
            class="absolute bottom-1.5"
            :class="[labelAlign(h.left), crowded && i % 2 ? '@max-2xl:hidden' : '']"
            :style="{ left: `${h.left}%` }"
          >{{ h.hour }}h</span>
        </div>
      </div>
      <div v-for="line in lines" :key="line.project" data-test="ruler-line" :class="LINE">
        <button type="button" data-test="delivery-filter" :data-project="line.project" :aria-pressed="project === line.project ? 'true' : 'false'" :title="line.project" :class="NAME" @click="emit('pick', line.project)">
          <ProjectMark :project-id="line.projectId" />
          <span class="min-w-0 grow truncate">{{ line.project }}</span>
          <span data-test="filter-chip-count" class="text-xs text-fg-subtle tabular-nums">{{ line.count }}</span>
        </button>
        <div class="relative mr-3 select-none">
          <span v-for="h in hours" :key="h.hour" class="absolute inset-y-0 w-px bg-line/70" :style="{ left: `${h.left}%` }" aria-hidden="true" />
          <span class="absolute inset-x-0 top-1/2 h-px bg-line-strong/60" aria-hidden="true" />
          <template v-for="n in line.notes" :key="n.id">
            <!-- The records of a faded line are not on the page: their notes only keep the picture of the day. -->
            <span v-if="line.faded" aria-hidden="true" :class="[NOTE, 'opacity-30', line.color ? '' : 'bg-fg-subtle']" :style="noteStyle(line.color, n.left, n.row)" />
            <button
              v-else
              type="button"
              data-test="ruler-mark"
              :aria-label="n.label"
              :title="n.label"
              class="cursor-pointer border-0 p-0 after:absolute after:-inset-1.5 after:content-[''] hover:ring-2 hover:ring-fg-muted focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary pointer-coarse:after:-inset-2.5"
              :class="[NOTE, line.color ? '' : 'bg-fg-subtle']"
              :style="noteStyle(line.color, n.left, n.row)"
              @click="emit('select', n.id)"
            />
          </template>
        </div>
      </div>
    </div>
    <button v-if="hidden > 0 || (all && counts.length > MAX_LINES)" type="button" data-test="ruler-more" :class="[LINK, 'mt-2 min-h-8 cursor-pointer border-0 bg-transparent p-0 pointer-coarse:min-h-11']" @click="all = !all">{{ all ? 'Mostrar menos projetos' : `Mostrar mais ${hidden} ${hidden === 1 ? 'projeto' : 'projetos'}` }}</button>
  </div>
</template>
