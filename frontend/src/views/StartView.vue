<script setup lang="ts">
import { computed, inject, onBeforeUnmount, watch } from 'vue'
import { RouterLink } from 'vue-router'
import { MOBILE_NAVIGATION_KEY } from '../mobileNavigation'
import { deliveryTitle, formatTime, localDay } from '../deliveries'
import { useDeliveriesStore } from '../stores/deliveries'
import { useProjectsStore } from '../stores/projects'
import { useSessionsStore } from '../stores/sessions'
import { isRestingWorker, needsYou } from '../conversation/needsYou'
import { isDiscarded, markLane } from '../conversation/marks'
import { useMinuteClock } from '../minuteClock'
import StartSessionRow from '../components/start/StartSessionRow.vue'
import ClaudeAuthStatus from '../components/start/ClaudeAuthStatus.vue'
import { BTN, ERROR } from '../components/ui/buttonStyles'
import { isWorking } from '../sessionState'

const COLUMN_ROWS = 8
const DELIVERED_ROWS = 4

const projects = useProjectsStore()
const sessions = useSessionsStore()
const deliveries = useDeliveriesStore()
const navigation = inject(MOBILE_NAVIGATION_KEY, undefined)

// "Com você": the conversations waiting for the user (the ones that ask first).
const waiting = computed(() =>
  sessions.withBots
    .filter((s) => s.display_state === 'waiting' && !isRestingWorker(s) && markLane(s) === 'now')
    .sort((a, b) => Number(needsYou(b)) - Number(needsYou(a))),
)
// "Mais N conversas" leads to the list of Conversas, which leaves the bots' conversations out: only the project ones past the rows count.
const waitingMore = computed(() => waiting.value.slice(COLUMN_ROWS).filter((s) => !s.bot).length)
const withYouText = computed(() => (waiting.value.length ? `${waiting.value.length} ${waiting.value.length === 1 ? 'conversa' : 'conversas'}` : ''))

const running = computed(() => sessions.withBots.filter((s) => isWorking(s) && !isDiscarded(s)))

// "Entregue hoje": the store is shared with the Entregas screen, which may have left another day in it.
// The day follows the clock, so a screen left open past midnight moves on to the new day.
const clock = useMinuteClock()
const today = computed(() => localDay(new Date(clock.value)))
const delivered = computed(() => (deliveries.day?.date === today.value ? [...deliveries.day.deliveries].sort((a, b) => a.finished_at - b.finished_at) : null))
const deliveredShown = computed(() => (delivered.value ?? []).slice(-DELIVERED_ROWS))
const deliveredProjects = computed(() => new Set((delivered.value ?? []).map((d) => d.project_id)).size)
const deliveredText = computed(() => {
  const n = delivered.value?.length ?? 0
  return n ? `${n} em ${deliveredProjects.value} ${deliveredProjects.value === 1 ? 'projeto' : 'projetos'}` : ''
})
const reloadDeliveries = () => deliveries.load(today.value)
void reloadDeliveries()
watch(today, () => { void reloadDeliveries() })
onBeforeUnmount(() => deliveries.release())

const SECTION = 'flex min-w-0 flex-col'
const SECTION_HEAD = 'flex h-[34px] items-center gap-2 border-b border-line-strong'
const SECTION_TITLE = 'm-0 text-[0.9375rem] font-semibold tracking-tight'
const SECTION_COUNT = 'font-mono text-[0.71875rem] text-fg-subtle tabular-nums'
const LINK = 'text-[0.8125rem] whitespace-nowrap text-info-soft no-underline hover:text-fg hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary'
const EMPTY = 'm-0 border-b border-line py-6 text-[0.8125rem] leading-relaxed text-fg-muted'
</script>

<template>
  <div class="h-full min-w-0 overflow-y-auto bg-surface">
    <div class="mx-auto flex w-full max-w-[1280px] flex-col gap-6 px-4 py-6 lg:px-10 lg:py-9">
      <header class="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-2">
        <button
          v-if="navigation?.enabled.value"
          type="button"
          data-test="start-mobile-menu"
          class="flex h-9 w-8 shrink-0 cursor-pointer items-center justify-center rounded-md border-0 bg-transparent text-fg-muted hover:bg-card hover:text-fg focus-visible:outline-2 focus-visible:outline-primary"
          aria-label="Abrir navegação"
          :aria-expanded="navigation.open.value"
          @click="navigation.toggle($event.currentTarget as HTMLElement)"
        >
          <svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" aria-hidden="true"><path d="M4 6h16M4 12h16M4 18h16" /></svg>
        </button>
        <h1 class="m-0 min-w-0 grow text-2xl font-semibold tracking-tight">Início</h1>
        <ClaudeAuthStatus />
      </header>

      <div class="grid min-w-0 items-start gap-x-9 gap-y-8 lg:grid-cols-3">
        <section data-test="start-with-you" aria-labelledby="with-you-title" :class="SECTION">
          <div :class="SECTION_HEAD">
            <h2 id="with-you-title" :class="SECTION_TITLE">Com você</h2>
            <span v-if="withYouText" :class="SECTION_COUNT">{{ withYouText }}</span>
          </div>
          <StartSessionRow v-for="session in waiting.slice(0, COLUMN_ROWS)" :key="session.session_id" data-test="start-waiting" :session="session" />
          <RouterLink v-if="waitingMore > 0" data-test="start-waiting-more" to="/sessions?estado=sua-vez" :class="[LINK, 'pt-3']">Mais {{ waitingMore }} {{ waitingMore === 1 ? 'conversa' : 'conversas' }}</RouterLink>
          <p v-if="!waiting.length" :class="EMPTY">Nada espera você agora.</p>
        </section>

        <section data-test="start-running-section" aria-labelledby="running-title" :class="SECTION">
          <div :class="SECTION_HEAD">
            <h2 id="running-title" :class="SECTION_TITLE">Em andamento</h2>
            <span v-if="running.length" :class="SECTION_COUNT">{{ running.length }}</span>
            <span class="flex-1" />
            <RouterLink to="/dashboard" :class="LINK">Ver no Painel</RouterLink>
          </div>
          <StartSessionRow v-for="session in running.slice(0, COLUMN_ROWS)" :key="session.session_id" data-test="start-running" :session="session" />
          <RouterLink v-if="running.length > COLUMN_ROWS" data-test="start-running-more" to="/dashboard" :class="[LINK, 'pt-3']">Mais {{ running.length - COLUMN_ROWS }} em andamento</RouterLink>
          <p v-if="!running.length" :class="EMPTY">Nenhuma conversa em execução.</p>
        </section>

        <section data-test="start-delivered-section" aria-labelledby="delivered-title" :class="SECTION">
          <div :class="SECTION_HEAD">
            <h2 id="delivered-title" :class="SECTION_TITLE">Entregue hoje</h2>
            <span v-if="deliveredText" :class="SECTION_COUNT">{{ deliveredText }}</span>
            <span class="flex-1" />
            <RouterLink to="/entregas" :class="LINK">Ver em Entregas</RouterLink>
          </div>
          <div v-if="deliveries.error" data-test="start-deliveries-error" :class="[ERROR, 'flex flex-wrap items-center gap-2 py-3']" role="alert">
            <span class="min-w-0">Não foi possível carregar as entregas. {{ deliveries.error }}</span>
            <button type="button" data-test="start-deliveries-retry" :class="BTN" @click="reloadDeliveries">Tentar novamente</button>
          </div>
          <div v-else-if="delivered === null" role="status" class="grid gap-3 py-4">
            <span class="sr-only">Carregando as entregas…</span>
            <span class="block h-4 max-w-[80%] rounded bg-panel" /><span class="block h-4 max-w-[65%] rounded bg-panel" /><span class="block h-4 max-w-[80%] rounded bg-panel" />
          </div>
          <template v-else>
            <component
              :is="d.session_id ? RouterLink : 'div'"
              v-for="d in deliveredShown"
              :key="d.id"
              v-bind="d.session_id ? { to: { name: 'session', params: { id: d.session_id } } } : {}"
              data-test="start-delivered"
              class="flex min-w-0 items-start gap-2.5 border-b border-line px-1 py-2.5 text-fg no-underline"
              :class="d.session_id ? 'hover:bg-panel focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary' : ''"
            >
              <span class="mt-[0.1875rem] w-[2.375rem] shrink-0 font-mono text-[0.71875rem] text-fg-subtle tabular-nums">{{ formatTime(d.finished_at) }}</span>
              <span class="flex min-w-0 grow flex-col gap-1">
                <span class="line-clamp-2 text-[0.84375rem] leading-5 [overflow-wrap:anywhere]">{{ deliveryTitle(d) }}</span>
                <span class="flex min-w-0 items-center gap-1.5 text-xs text-fg-muted">
                  <span class="size-2 shrink-0 rounded-[2px]" :style="{ backgroundColor: (d.project_id === null ? undefined : projects.byId(d.project_id))?.color ?? 'var(--color-fg-subtle)' }" />
                  <span class="truncate">{{ d.project_name }}</span>
                </span>
              </span>
            </component>
            <RouterLink v-if="delivered.length > DELIVERED_ROWS" data-test="start-delivered-more" to="/entregas" :class="[LINK, 'pt-3']">Mais {{ delivered.length - DELIVERED_ROWS }} {{ delivered.length - DELIVERED_ROWS === 1 ? 'entrega' : 'entregas' }} de hoje</RouterLink>
            <p v-if="!delivered.length" :class="EMPTY">Nada entregue hoje ainda.</p>
          </template>
        </section>
      </div>
    </div>
  </div>
</template>
