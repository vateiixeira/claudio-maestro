<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import DayRuler from '../components/deliveries/DayRuler.vue'
import ProjectTag from '../components/conversation/ProjectTag.vue'
import BotAvatar from '../components/bots/BotAvatar.vue'
import DisplayStateIcon from '../components/DisplayStateIcon.vue'
import IconAlert from '../components/icons/IconAlert.vue'
import IconCheck from '../components/icons/IconCheck.vue'
import IconChevron from '../components/icons/IconChevron.vue'
import IconCopy from '../components/icons/IconCopy.vue'
import LoadStatus from '../components/LoadStatus.vue'
import PageFrame from '../components/ui/PageFrame.vue'
import ProjectMark from '../components/ui/ProjectMark.vue'
import { BTN, BTN_PRIMARY, BTN_QUIET, ERROR, LINK } from '../components/ui/buttonStyles'
import { botRoute } from '../bots/routes'
import { deliveriesMarkdown, deliveryMarkdown, deliveryTitle, formatDayLong, formatTime, localDay, parseDay, projectCounts, projectMarkdown, shiftDay } from '../deliveries'
import { readDeliveriesDetail, writeDeliveriesDetail } from '../deliveriesDetailPref'
import { deliveriesShortcut } from '../deliveriesShortcut'
import { useDeliveriesStore } from '../stores/deliveries'
import { useProjectsStore } from '../stores/projects'
import { useSessionsStore } from '../stores/sessions'
import { sessionTitle } from '../sessionTitle'
import type { Delivery } from '../types/api'
import { useUrlFilter } from '../urlFilter'

const route = useRoute()
const router = useRouter()
const store = useDeliveriesStore()
const projects = useProjectsStore()
const sessions = useSessionsStore()

// Only a real date, today or earlier; anything else in `?dia=` falls back to today.
const isDay = (v: unknown): v is string => typeof v === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(v) && localDay(parseDay(v)) === v && v <= localDay()
const day = computed(() => (isDay(route.query.dia) ? route.query.dia : localDay()))
const isToday = computed(() => day.value >= localDay())
// While another day loads, the previous one stays on screen, dimmed, instead of vanishing.
const shown = computed(() => (store.day && (store.day.date === day.value || store.loading) ? store.day : null))
const stale = computed(() => !!shown.value && shown.value.date !== day.value)
const hasContent = computed(() => !!shown.value && (shown.value.deliveries.length > 0 || shown.value.in_progress.length > 0))
const pendingCount = computed(() => (shown.value?.deliveries ?? []).filter((d) => d.status === 'pending').length)
const colorOf = (id: number | null | undefined) => (id == null ? undefined : projects.byId(id)?.color)
const counts = computed(() => projectCounts(shown.value?.deliveries ?? []))
// The timeline: records in the order they finished.
const ordered = computed(() => [...(shown.value?.deliveries ?? [])].sort((a, b) => a.finished_at - b.finished_at || a.id - b.id))

// The project picked in the ruler lives in the address (`?projeto=<name>`; empty is all of them). A day without records of
// it goes back to all, but only once that day is here.
const picked = useUrlFilter('projeto')
const hasPicked = computed(() => counts.value.some((c) => c.project === picked.value))
const project = computed(() => (picked.value && hasPicked.value ? picked.value : null))
watch([shown, counts, stale], () => {
  if (picked.value && shown.value && !stale.value && !hasPicked.value) picked.value = ''
}, { immediate: true })
function pick(name: string | null): void {
  picked.value = name === null || name === project.value ? '' : name
}
const visible = computed(() => (project.value === null ? ordered.value : ordered.value.filter((d) => d.project_name === project.value)))
// The name of the project is written once for a run of records of the same one.
const startsProject = (i: number) => i === 0 || visible.value[i - 1]!.project_name !== visible.value[i]!.project_name

// What is still open, with what this tab knows of each conversation: one of a bot shows its face, not a project.
const inProgress = computed(() => (shown.value?.in_progress ?? []).map((s) => {
  const session = sessions.find(s.session_id)
  const bot = session?.bot ?? null
  return {
    ...s,
    bot,
    title: session ? sessionTitle(session) : s.title,
    where: bot ? bot.name : s.project_name,
    to: bot ? botRoute(bot.id, s.session_id) : `/sessions/${s.session_id}`,
  }
}))
const summary = computed(() => {
  const n = shown.value?.deliveries.length ?? 0
  if (!n) return 'Nenhuma entrega.'
  const p = counts.value.length
  const text = `${n} ${n === 1 ? 'entrega' : 'entregas'} em ${p} ${p === 1 ? 'projeto' : 'projetos'}.`
  const open = pendingCount.value
  if (!open) return text
  return `${text} ${open} ${open === 1 ? 'resumo ainda sendo escrito' : 'resumos ainda sendo escritos'}.`
})

// Summary mode shows the first bullet of each record; detailed mode (kept between visits) shows them all.
const detailed = ref(readDeliveriesDetail())
function toggleDetail(): void {
  detailed.value = !detailed.value
  writeDeliveriesDetail(detailed.value)
}
const expanded = ref<Record<number, boolean>>({})
const isOpen = (d: Delivery) => detailed.value || !!expanded.value[d.id]
const visibleBullets = (d: Delivery) => (isOpen(d) ? d.bullets : d.bullets.slice(0, 1))
function toggleBullets(id: number): void {
  expanded.value = { ...expanded.value, [id]: !expanded.value[id] }
}

const copied = ref<'idle' | 'done' | 'failed'>('idle')
const copiedDelivery = ref<number | null>(null)
const copyStatus = computed(() => (copied.value === 'done' ? 'Copiado' : copiedDelivery.value !== null ? 'Entrega copiada' : ''))

const COPIED_MS = 2000
let copiedTimer: ReturnType<typeof setTimeout> | undefined
function clearCopiedTimer(): void {
  clearTimeout(copiedTimer)
  copiedTimer = undefined
}
function resetCopied(): void {
  clearCopiedTimer()
  copied.value = 'idle'
  copiedDelivery.value = null
}
function flashCopied(): void {
  clearCopiedTimer()
  copiedTimer = setTimeout(resetCopied, COPIED_MS)
}

// The record flashed after a tap on the ruler.
const highlighted = ref<number | null>(null)
let highlightTimer: ReturnType<typeof setTimeout> | undefined

watch(day, (d) => { resetCopied(); clearTimeout(highlightTimer); highlighted.value = null; void store.load(d) }, { immediate: true })

function go(d: string): void {
  void router.push({ name: 'deliveries', query: { ...(d === localDay() ? {} : { dia: d }), ...(picked.value ? { projeto: picked.value } : {}) } })
}

async function copyText(text: string, done: () => void): Promise<void> {
  try {
    await navigator.clipboard.writeText(text)
    done()
    flashCopied()
  } catch {
    clearCopiedTimer()
    copiedDelivery.value = null
    copied.value = 'failed'
  }
}

// With a project picked, the button copies only that project (and says so).
async function copy(): Promise<void> {
  if (!shown.value || stale.value) return
  const text = project.value === null ? deliveriesMarkdown(shown.value) : projectMarkdown(shown.value, project.value)
  await copyText(text, () => { copiedDelivery.value = null; copied.value = 'done' })
}

async function copyDelivery(d: Delivery): Promise<void> {
  if (!shown.value || stale.value) return
  await copyText(deliveryMarkdown(d), () => { copied.value = 'idle'; copiedDelivery.value = d.id })
}

// "‹" and "›" skip the days without records when the server knows them; they never go past today.
const known = computed(() => (shown.value?.date === day.value ? shown.value : null))
const prevTarget = computed(() => known.value?.prev_day || shiftDay(day.value, -1))
const nextTarget = computed(() => {
  const next = known.value?.next_day
  return next && next > day.value && next <= localDay() ? next : shiftDay(day.value, 1)
})

// Tapping a note on the ruler scrolls the timeline to the record and flashes it.
const root = ref<HTMLElement | null>(null)
const HIGHLIGHT_MS = 1500
function showDelivery(id: number): void {
  const el = root.value?.querySelector<HTMLElement>(`[data-delivery-id="${id}"]`)
  if (!el) return
  const reduce = window.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches
  el.scrollIntoView?.({ block: 'nearest', inline: 'nearest', behavior: reduce ? 'auto' : 'smooth' })
  clearTimeout(highlightTimer)
  highlighted.value = id
  highlightTimer = setTimeout(() => { highlighted.value = null }, HIGHLIGHT_MS)
}

function onKey(event: KeyboardEvent): void {
  const action = deliveriesShortcut(event)
  if (action === 'prev') {
    event.preventDefault()
    go(prevTarget.value)
  } else if (action === 'next') {
    if (isToday.value) return
    event.preventDefault()
    go(nextTarget.value)
  } else if (action === 'copy' && hasContent.value && !stale.value) {
    event.preventDefault()
    void copy()
  }
}
onMounted(() => document.addEventListener('keydown', onKey))
onBeforeUnmount(() => {
  document.removeEventListener('keydown', onKey)
  clearCopiedTimer()
  clearTimeout(highlightTimer)
  store.release()
})
</script>

<template>
  <PageFrame :title="formatDayLong(day)">
    <template #lead><span v-if="shown" data-test="day-summary">{{ summary }}</span><span v-else>&nbsp;</span></template>
    <template #actions>
      <!-- On a phone the days come first and take the whole line; the width is of the page (a container), less its margins. -->
      <div class="flex flex-wrap items-center gap-2 @max-xl:w-[calc(100cqw-3rem)]">
        <button data-test="toggle-detail" type="button" :aria-pressed="detailed" :class="[BTN, '@max-xl:grow aria-pressed:border-primary aria-pressed:bg-card']" @click="toggleDetail">Texto completo</button>
        <div data-test="day-nav" class="flex h-9 items-stretch divide-x divide-line-strong overflow-hidden rounded-lg border border-line-strong @max-xl:order-first @max-xl:w-full pointer-coarse:h-11">
          <button data-test="prev-day" type="button" aria-label="Dia anterior" title="Dia anterior (←)" class="flex w-10 items-center justify-center text-fg hover:bg-card focus-visible:-outline-offset-2! @max-xl:w-14" @click="go(prevTarget)"><IconChevron :size="14" class="rotate-180" /></button>
          <button data-test="today" type="button" class="grow px-3 text-sm text-fg hover:bg-card focus-visible:-outline-offset-2! disabled:cursor-default disabled:text-fg-subtle disabled:hover:bg-transparent" :disabled="isToday" @click="go(localDay())">Hoje</button>
          <button data-test="next-day" type="button" aria-label="Próximo dia" title="Próximo dia (→)" class="flex w-10 items-center justify-center text-fg hover:bg-card focus-visible:-outline-offset-2! disabled:cursor-default disabled:text-fg-subtle disabled:hover:bg-transparent @max-xl:w-14" :disabled="isToday" @click="go(nextTarget)"><IconChevron :size="14" /></button>
        </div>
        <button data-test="copy" type="button" title="Shift+C" :class="[BTN_PRIMARY, '@max-xl:grow']" :disabled="!hasContent || stale" @click="copy">
          <IconCopy :size="14" />{{ copied === 'done' ? 'Copiado' : project === null ? 'Copiar o dia' : 'Copiar este projeto' }}
        </button>
        <span data-test="copy-status" class="sr-only" aria-live="polite">{{ copyStatus }}</span>
      </div>
    </template>

    <div ref="root" class="flex flex-col gap-6">
      <p v-if="copied === 'failed'" role="alert" :class="ERROR">Não foi possível copiar.</p>
      <div v-if="store.error" role="alert" class="flex flex-wrap items-center gap-3">
        <p :class="ERROR">{{ store.error }}</p>
        <button type="button" data-test="retry-day" :class="BTN" @click="store.load(day)">Tentar de novo</button>
      </div>

      <div v-if="shown" data-test="day-content" :aria-busy="stale" class="flex flex-col gap-8" :class="stale ? 'is-stale' : ''">
        <DayRuler v-if="shown.deliveries.length" :deliveries="shown.deliveries" :project="project" @select="showDelivery" @pick="pick" />

        <div data-test="day-board" class="grid grid-cols-[minmax(0,1fr)] items-start gap-10" :class="inProgress.length ? '@5xl:grid-cols-[minmax(0,1fr)_18rem]' : ''">
          <div v-if="!shown.deliveries.length" class="py-4 text-sm text-fg-muted">
            <p class="m-0 text-base font-semibold text-fg">Nada finalizado neste dia.</p>
            <p class="m-0 mt-1 max-w-prose leading-relaxed">Ao finalizar uma conversa, o que ela entregou é resumido e aparece aqui.</p>
          </div>
          <ol v-else data-test="delivery-timeline" class="relative m-0 flex max-w-[52rem] list-none flex-col p-0 before:absolute before:top-2 before:bottom-6 before:left-[0.40625rem] before:w-px before:bg-line @2xl:before:left-[4.40625rem]">
            <li
              v-for="(d, i) in visible" :key="d.id" data-test="delivery" :data-delivery-id="d.id"
              :data-highlighted="highlighted === d.id ? 'true' : undefined"
              class="relative grid grid-cols-[0.875rem_auto_minmax(0,1fr)_auto] gap-x-3 rounded-lg pb-6 data-[highlighted=true]:bg-card data-[highlighted=true]:ring-1 data-[highlighted=true]:ring-line-strong @2xl:grid-cols-[3.25rem_0.875rem_minmax(0,1fr)_auto]"
            >
              <span data-test="delivery-time" class="col-start-2 row-start-1 text-[0.8125rem] leading-6 text-fg-muted tabular-nums @2xl:col-start-1 @2xl:row-span-2 @2xl:text-right">{{ formatTime(d.finished_at) }}</span>
              <span
                data-test="delivery-dot"
                aria-hidden="true"
                class="col-start-1 row-start-1 mt-[7px] h-[10px] w-[13px] -rotate-[24deg] rounded-[50%] ring-4 ring-surface @2xl:col-start-2"
                :class="colorOf(d.project_id) ? '' : 'bg-fg-subtle'"
                :style="colorOf(d.project_id) ? { backgroundColor: colorOf(d.project_id) } : undefined"
              />
              <template v-if="startsProject(i)">
                <ProjectTag v-if="d.project_id != null && projects.byId(d.project_id)" class="col-start-3 row-start-1 min-h-6 justify-center" :project-id="d.project_id" />
                <span v-else data-test="project-tag" class="col-start-3 row-start-1 flex min-h-6 min-w-0 items-center gap-1.5 text-xs text-fg-muted">
                  <ProjectMark :project-id="null" />
                  <span class="truncate">{{ d.project_name }}</span>
                </span>
              </template>
              <span v-else data-test="project-tag" class="sr-only">{{ d.project_name }}</span>
              <div class="col-start-2 col-end-4 row-start-2 min-w-0 @2xl:col-start-3">
                <h2 class="m-0 text-base leading-6 font-semibold break-words text-fg">
                  <RouterLink v-if="d.session_id" :to="`/sessions/${d.session_id}`" class="text-inherit no-underline hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary">{{ deliveryTitle(d) }}</RouterLink>
                  <template v-else>{{ deliveryTitle(d) }}</template>
                </h2>
                <ul v-if="d.bullets.length" class="m-0 mt-1 text-sm leading-relaxed break-words text-fg-muted" :class="isOpen(d) ? 'list-disc space-y-1 pl-4 marker:text-fg-subtle' : 'list-none p-0'">
                  <!-- A lone long topic is never cut: there would be no "Mais" to read the rest. -->
                  <li v-for="(b, j) in visibleBullets(d)" :key="j" :class="isOpen(d) || d.bullets.length === 1 ? '' : 'line-clamp-2'">{{ b }}</li>
                </ul>
                <button
                  v-if="!detailed && d.bullets.length > 1" data-test="more-bullets" type="button" :aria-expanded="!!expanded[d.id]"
                  :class="[LINK, 'mt-1 inline-flex min-h-7 cursor-pointer items-center gap-1 border-0 bg-transparent p-0 pointer-coarse:min-h-11']"
                  @click="toggleBullets(d.id)"
                >{{ expanded[d.id] ? 'Mostrar menos' : `Mais ${d.bullets.length - 1} ${d.bullets.length - 1 === 1 ? 'item' : 'itens'}` }}</button>
                <p v-if="d.status === 'pending'" class="m-0 mt-2 flex items-center gap-1.5 text-sm text-fg-muted"><DisplayStateIcon display="running" :size="13" />Resumindo…</p>
                <p v-if="store.actionErrors[d.id]" role="alert" class="mt-2!" :class="ERROR">{{ store.actionErrors[d.id] }}</p>
                <div v-if="d.status === 'error' || d.status === 'title_only'" class="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-sm">
                  <span v-if="d.status === 'error'" class="flex min-w-0 items-start gap-1.5 text-diff-del-fg">
                    <span data-test="error-icon" class="mt-0.5 flex"><IconAlert :size="14" /></span>
                    <span class="min-w-0 break-words">{{ d.error }}</span>
                  </span>
                  <span v-else class="text-[0.8125rem] text-fg-subtle">só título</span>
                  <button
                    v-if="shown.agent_enabled"
                    data-test="summarize" type="button"
                    :class="[BTN_QUIET, 'h-8']"
                    :disabled="store.busy[d.id]"
                    @click="store.summarize(d.id)"
                  >{{ d.status === 'error' ? 'Tentar de novo' : 'Resumir' }}</button>
                </div>
              </div>
              <button
                data-test="copy-delivery" type="button"
                aria-label="Copiar esta entrega" title="Copiar esta entrega"
                :data-copied="copiedDelivery === d.id ? 'true' : undefined"
                class="col-start-4 row-span-2 row-start-1 flex size-8 items-center justify-center rounded-lg border-0 bg-transparent p-0 text-fg-subtle hover:bg-card hover:text-fg focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary pointer-coarse:size-11"
                @click="copyDelivery(d)"
              ><IconCheck v-if="copiedDelivery === d.id" :size="14" class="text-ok" /><IconCopy v-else :size="14" /></button>
            </li>
          </ol>

          <section v-if="inProgress.length" data-test="in-progress" aria-labelledby="in-progress-title" class="min-w-0">
            <div class="flex min-h-9 items-end gap-2 border-b border-line-strong pb-1.5">
              <DisplayStateIcon class="mb-1" display="running" :size="14" />
              <h2 id="in-progress-title" class="m-0 text-base font-semibold text-fg">Em andamento</h2>
              <span data-test="lane-count" class="text-[0.8125rem] text-fg-subtle tabular-nums">{{ inProgress.length }}</span>
            </div>
            <ul class="m-0 list-none p-0">
              <li v-for="s in inProgress" :key="s.session_id">
                <RouterLink
                  :to="s.to" :title="s.short ?? undefined"
                  class="flex min-w-0 items-start gap-2.5 border-b border-line px-1 py-2.5 text-fg no-underline hover:bg-card focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-primary"
                >
                  <BotAvatar v-if="s.bot" :bot="s.bot" :size="20" decorative />
                  <ProjectMark v-else :project-id="s.project_id" :size="20" />
                  <span class="flex min-w-0 flex-col gap-0.5">
                    <span data-test="in-progress-name" class="line-clamp-2 text-sm leading-snug">{{ s.title }}</span>
                    <span class="truncate text-xs text-fg-muted">{{ s.where }}</span>
                  </span>
                </RouterLink>
              </li>
            </ul>
          </section>
        </div>
      </div>
      <LoadStatus v-else-if="store.loading" state="loading" />
    </div>
  </PageFrame>
</template>
