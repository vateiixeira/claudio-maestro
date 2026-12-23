<script setup lang="ts">
import { computed, onMounted } from 'vue'
import { RouterLink } from 'vue-router'
import NowRow from '../components/dashboard/NowRow.vue'
import LoadStatus from '../components/LoadStatus.vue'
import DisplayStateIcon from '../components/DisplayStateIcon.vue'
import MarkIcon from '../components/MarkIcon.vue'
import ProjectTag from '../components/conversation/ProjectTag.vue'
import { formatReset, resetPhrase } from '../components/sidebar/usageFormat'
import BarRows, { type BarRow } from '../components/ui/BarRows.vue'
import FigureStrip, { type Figure } from '../components/ui/FigureStrip.vue'
import PageFrame from '../components/ui/PageFrame.vue'
import { LINK } from '../components/ui/buttonStyles'
import { hasRequest, isDiscarded, markLane } from '../conversation/marks'
import { isRestingWorker, waitsForYou } from '../conversation/needsYou'
import { formatActivity } from '../format'
import { useLoadState } from '../loadState'
import { useMinuteClock } from '../minuteClock'
import { changedCount, repoLabel, useGitStore } from '../stores/git'
import { useProjectsStore } from '../stores/projects'
import { useSessionsStore } from '../stores/sessions'
import { useUsageStore } from '../stores/usage'
import { useWaitingCount, useWaitingItems } from '../shellNav'
import type { Session } from '../types/api'
import { isWorking } from '../sessionState'
import { sessionTitle } from '../sessionTitle'

const sessions = useSessionsStore()
const projects = useProjectsStore()
const git = useGitStore()
const usage = useUsageStore()
const loadState = useLoadState()
const clock = useMinuteClock()

const NOW_LIMIT = 6
const FINISHED_LIMIT = 8
const CHANGES_LIMIT = 6

// Every limit of the plan the server read: the session, the week and the ones of a single model.
const SEVERITY: Record<string, string> = { critical: 'var(--color-diff-del-fg)', warning: 'var(--color-warning-soft)' }
const usageRows = computed<BarRow[]>(() =>
  (usage.snapshot?.enabled ? usage.snapshot.limits : []).map((limit) => {
    const reset = formatReset(limit.resets_at, clock.value)
    return {
      key: `${limit.kind}-${limit.label}`,
      label: limit.label.replace(' · ', ', '),
      value: limit.percent,
      text: `${limit.percent}%${reset ? `, renova ${resetPhrase(reset)}` : ''}`,
      color: SEVERITY[limit.severity] ?? 'var(--color-ok)',
    }
  }),
)

// Only what is for now or for review gets a row; sessions on hold or blocked stay out. The bots' conversations count here as in the Caixa.
const active = computed(() => sessions.withBots.filter((s) => (isWorking(s) || (s.display_state === 'waiting' && !isRestingWorker(s))) && markLane(s) !== 'later' && !isDiscarded(s)))
// What waits for you first (a request before news), then running, then the ones that only answered; newest first inside each group.
const nowRank = (s: Session) => (waitsForYou(s) ? (hasRequest(s) ? 0 : 1) : s.display_state === 'running' ? 2 : s.display_state === 'background' ? 3 : 4)
const nowRows = computed(() =>
  [...active.value]
    .sort((a, b) => nowRank(a) - nowRank(b) || b.last_activity_at - a.last_activity_at)
    .slice(0, NOW_LIMIT),
)
// "Running" is a fact, not a queue: it counts the ones on hold too.
const running = computed(() => sessions.withBots.filter((s) => isWorking(s) && !isDiscarded(s)).length)
// The count of the Caixa, items of the bots included.
const waiting = useWaitingCount()
const waitingItems = useWaitingItems()
const toReview = computed(() => sessions.withBots.filter((s) => s.display_state !== 'finished' && markLane(s) === 'review').length)

const startOfToday = () => { const d = new Date(); return new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime() / 1000 }
const finishedToday = computed(() => {
  const since = startOfToday()
  return sessions.all.filter((s) => s.finished && (s.finished_at ?? 0) >= since).sort((a, b) => (b.finished_at ?? 0) - (a.finished_at ?? 0))
})

const changedFiles = (projectId: number) => git.reposFor(projectId).reduce((sum, r) => sum + changedCount(r), 0)
// The projects that have changes, the biggest first; the ones git has not answered for yet are not "without changes".
const changed = computed(() =>
  projects.regular
    .map((project, index) => ({ project, index, files: changedFiles(project.id) }))
    .filter((p) => p.files > 0)
    .sort((a, b) => b.files - a.files || a.index - b.index),
)
const changedShown = computed(() => changed.value.slice(0, CHANGES_LIMIT))
const plural = (files: number) => `${files} ${files === 1 ? 'arquivo' : 'arquivos'}`
const changeRows = computed<BarRow[]>(() => changedShown.value.map(({ project, files }) => ({
  key: project.id,
  label: project.name,
  note: git.reposFor(project.id)[0] ? repoLabel(git.reposFor(project.id)[0]!) : '',
  value: files,
  text: plural(files),
  color: project.color,
  projectId: project.id,
  to: { name: 'project', params: { id: project.id }, query: { visao: 'git' } },
})))
const hiddenChanged = computed(() => changed.value.length - changedShown.value.length)
const clean = computed(() => projects.regular.filter((p) => git.isLoaded(p.id) && changedFiles(p.id) === 0).length)
const changesMore = computed(() => {
  const parts: string[] = []
  if (hiddenChanged.value > 0) parts.push(`Mais ${hiddenChanged.value} com alterações`)
  if (clean.value > 0) parts.push(clean.value === 1 ? '1 projeto sem alterações fica fora da lista' : `${clean.value} projetos sem alterações ficam fora da lista`)
  return parts.join(', ')
})

onMounted(() => projects.regular.forEach((p) => git.ensure(p.id)))

const figures = computed<Figure[]>(() => [
  { id: 'running', value: running.value, label: 'Em execução', to: '/inbox?aba=em-execucao' },
  { id: 'waiting', value: waiting.value, label: 'Espera você', detail: waitingItems.value ? `${waitingItems.value} ${waitingItems.value === 1 ? 'é item de bot' : 'são itens de bots'}` : undefined, to: '/inbox?aba=pede-voce' },
  { id: 'review', value: toReview.value, label: 'Para revisar', to: '/inbox?aba=para-revisar' },
  { id: 'finished-today', value: finishedToday.value.length, label: 'Finalizadas hoje', to: '/entregas' },
  {
    id: 'projects-changes',
    value: changed.value.length,
    label: 'Projetos com alterações',
    detail: changed.value.length ? plural(changed.value.reduce((sum, p) => sum + p.files, 0)) : undefined,
    to: { name: 'dashboard', hash: '#dashboard-alteracoes' },
  },
])
// The last figure points to a list of this same page: the page scrolls inside its frame, which the hash alone does not move.
function onFigureClick(event: MouseEvent) {
  if (!(event.target instanceof Element) || !event.target.closest('[data-test="figure-projects-changes"]')) return
  document.getElementById('dashboard-alteracoes')?.scrollIntoView?.({ block: 'start' })
}

const SECTION_HEAD = 'flex min-h-9 items-end gap-2 border-b border-line-strong pb-1.5'
const SECTION_TITLE = 'm-0 text-base font-semibold'
const SECTION_COUNT = 'text-[0.8125rem] text-fg-subtle tabular-nums'
const EMPTY = 'm-0 py-4 text-sm leading-relaxed text-fg-muted'
</script>

<template>
  <PageFrame title="Painel">
    <LoadStatus v-if="loadState !== 'ready'" :state="loadState" />
    <div v-else class="flex flex-col gap-9">
      <div @click="onFigureClick">
        <FigureStrip :figures="figures" label="Números de agora">
          <template #icon-running><DisplayStateIcon display="running" :size="18" :none="running === 0" /></template>
          <template #icon-waiting><DisplayStateIcon display="waiting" :size="18" :none="waiting === 0" /></template>
          <template #icon-review><MarkIcon mark="review" class="text-fg-subtle" /></template>
          <template #icon-finished-today><DisplayStateIcon display="finished" :size="18" /></template>
        </FigureStrip>
      </div>

      <section aria-labelledby="now-title" class="flex min-w-0 flex-col">
        <div :class="SECTION_HEAD">
          <h2 id="now-title" :class="SECTION_TITLE">Agora</h2>
          <span v-if="running" data-test="now-running-count" :class="SECTION_COUNT">{{ running }} em execução</span>
          <span class="flex-1" />
          <RouterLink v-if="active.length > NOW_LIMIT" data-test="now-more" to="/inbox?aba=todas" :class="LINK">Ver as {{ active.length }} na Caixa</RouterLink>
        </div>
        <p v-if="active.length === 0" data-test="now-empty" :class="EMPTY">Nenhuma conversa ativa agora.</p>
        <NowRow v-for="s in nowRows" :key="s.session_id" :session="s" />
      </section>

      <div class="grid min-w-0 grid-cols-[minmax(0,1fr)] items-start gap-x-12 gap-y-9 @4xl:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
        <section data-test="finished-today" aria-labelledby="finished-title" class="flex min-w-0 flex-col">
          <div :class="SECTION_HEAD">
            <h2 id="finished-title" :class="SECTION_TITLE">Finalizadas hoje</h2>
            <span v-if="finishedToday.length" :class="SECTION_COUNT">{{ finishedToday.length }}</span>
            <span class="flex-1" />
            <RouterLink v-if="finishedToday.length > FINISHED_LIMIT" data-test="finished-more" to="/entregas" :class="LINK">Mais {{ finishedToday.length - FINISHED_LIMIT }} em Entregas</RouterLink>
          </div>
          <p v-if="finishedToday.length === 0" :class="EMPTY">Nada finalizado hoje ainda.</p>
          <div
            v-for="s in finishedToday.slice(0, FINISHED_LIMIT)"
            :key="s.session_id"
            data-test="finished-row"
            class="relative grid min-h-11 grid-cols-[minmax(0,1fr)_auto] items-center gap-x-3 gap-y-0.5 border-b border-line px-1 py-2 hover:bg-card"
          >
            <RouterLink
              data-test="finished-row-link"
              :to="{ name: 'session', params: { id: s.session_id } }"
              class="line-clamp-2 min-w-0 text-sm text-fg no-underline after:absolute after:inset-0 focus-visible:outline-none! focus-visible:after:ring-2 focus-visible:after:ring-primary focus-visible:after:ring-inset"
              :class="s.unread ? 'font-medium' : ''"
            >{{ sessionTitle(s) }}</RouterLink>
            <span class="row-span-2 self-start pt-0.5 text-right text-xs whitespace-nowrap text-fg-subtle tabular-nums">{{ formatActivity(s.finished_at ?? s.last_activity_at) }}</span>
            <ProjectTag :project-id="s.project_id" />
          </div>
        </section>

        <div class="flex min-w-0 flex-col gap-9">
          <section id="dashboard-alteracoes" data-test="changes-list" aria-labelledby="changes-title" class="flex min-w-0 scroll-mt-4 flex-col">
            <div :class="SECTION_HEAD">
              <h2 id="changes-title" :class="SECTION_TITLE">Projetos com alterações</h2>
              <span v-if="changed.length" :class="SECTION_COUNT">{{ changed.length }}</span>
            </div>
            <p v-if="changed.length === 0" :class="EMPTY">Nenhum projeto com alterações.</p>
            <BarRows v-else class="pt-1.5" :rows="changeRows" label="Arquivos alterados por projeto" />
            <p v-if="changesMore" data-test="changes-more" class="m-0 pt-2 text-[0.8125rem] text-fg-subtle">{{ changesMore }}</p>
          </section>

          <section v-if="usageRows.length" data-test="dashboard-usage" aria-labelledby="usage-title" class="flex min-w-0 flex-col">
            <div :class="SECTION_HEAD">
              <h2 id="usage-title" :class="SECTION_TITLE">Uso do plano</h2>
              <span v-if="usage.snapshot?.plan" data-test="dashboard-plan" :class="SECTION_COUNT">{{ usage.snapshot.plan }}</span>
            </div>
            <BarRows class="pt-1.5" :class="{ 'is-stale': usage.snapshot?.error }" :rows="usageRows" :max="100" label="Quanto do plano já foi usado" />
            <p v-if="usage.snapshot?.error" data-test="dashboard-usage-error" class="m-0 pt-2 text-[0.8125rem] text-fg-subtle">A última leitura falhou. Estes números são da anterior.</p>
          </section>
        </div>
      </div>
    </div>
  </PageFrame>
</template>
