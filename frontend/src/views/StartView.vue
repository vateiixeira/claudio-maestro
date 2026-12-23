<script setup lang="ts">
import { computed, onBeforeUnmount, watch } from 'vue'
import { RouterLink } from 'vue-router'
import IconFermata from '../components/icons/IconFermata.vue'
import DayScore from '../components/start/DayScore.vue'
import ProjectMark from '../components/ui/ProjectMark.vue'
import { deliveryTitle, formatDayLong, formatTime, localDay } from '../deliveries'
import { useDeliveriesStore } from '../stores/deliveries'
import { useSessionsStore } from '../stores/sessions'
import { waitsForYou } from '../conversation/needsYou'
import { matchesConversationsState } from '../conversationList'
import { useWaitingItems } from '../shellNav'
import { isDiscarded } from '../conversation/marks'
import { useMinuteClock } from '../minuteClock'
import StartSessionRow from '../components/start/StartSessionRow.vue'
import ClaudeAuthStatus from '../components/start/ClaudeAuthStatus.vue'
import { BTN, ERROR } from '../components/ui/buttonStyles'
import { isWorking } from '../sessionState'

const COLUMN_ROWS = 8
const ANSWERED_ROWS = 3
const DELIVERED_ROWS = 4

const sessions = useSessionsStore()
const deliveries = useDeliveriesStore()

// "Espera você": the one rule of the app, the same number as the Caixa. The items of the bots are part of it.
const waiting = computed(() => sessions.withBots.filter(waitsForYou))
const items = useWaitingItems()
const many = (n: number, one: string, other: string) => `${n} ${n === 1 ? one : other}`
const waitingTotal = computed(() => waiting.value.length + items.value)
// "Já responderam": stopped after an answer that was read. Nobody asks for anything, so it is another list, with another sign.
const answered = computed(() => sessions.withBots.filter((s) => matchesConversationsState(s, 'ja-responderam')))
const answeredShown = computed(() => answered.value.slice(0, Math.max(ANSWERED_ROWS, COLUMN_ROWS - waiting.value.length)))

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
const allDelivered = computed(() => delivered.value ?? [])
const seconds = computed(() => Math.floor(clock.value / 1000))

// The headline answers first: how many things wait for you. The rest of the day is one line under it.
const headline = computed(() => {
  if (!sessions.loaded) return 'Início'
  if (waitingTotal.value) {
    const parts = [waiting.value.length ? many(waiting.value.length, 'conversa', 'conversas') : '', items.value ? many(items.value, 'item', 'itens') : ''].filter(Boolean)
    return `${parts.join(' e ')} ${waitingTotal.value === 1 ? 'espera' : 'esperam'} você`
  }
  const n = running.value.length
  return n ? `${n} ${n === 1 ? 'conversa' : 'conversas'} em andamento` : 'Nada espera você agora'
})
const dayLine = computed(() => {
  const parts = [formatDayLong(today.value)]
  if (waitingTotal.value && running.value.length) parts.push(`${running.value.length} em andamento`)
  if (delivered.value?.length) parts.push(`${delivered.value.length} ${delivered.value.length === 1 ? 'entrega' : 'entregas'}`)
  return parts.join(', ')
})

const reloadDeliveries = () => deliveries.load(today.value)
void reloadDeliveries()
watch(today, () => { void reloadDeliveries() })
onBeforeUnmount(() => deliveries.release())

const SECTION = 'flex min-w-0 flex-col'
const SECTION_HEAD = 'flex min-h-9 items-end gap-2 border-b border-line-strong pb-1.5'
const SECTION_TITLE = 'm-0 shrink-0 text-base font-semibold'
const SECTION_COUNT = 'min-w-0 truncate text-[0.8125rem] text-fg-subtle tabular-nums'
const LINK = 'shrink-0 text-[0.8125rem] whitespace-nowrap text-fg-muted underline decoration-line-strong underline-offset-4 hover:text-fg focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary'
const EMPTY = 'm-0 py-5 text-sm leading-relaxed text-fg-muted'
</script>

<template>
  <div class="h-full min-w-0 overflow-y-auto bg-surface">
    <div class="mx-auto flex w-full max-w-[1360px] flex-col gap-9 px-4 py-6 lg:px-10 lg:py-8">
      <header class="flex min-w-0 flex-wrap items-end justify-between gap-x-6 gap-y-3">
        <div class="min-w-0">
          <h1 data-test="start-headline" class="m-0 flex items-center gap-3 text-[1.75rem] leading-tight font-semibold tracking-[-0.025em] text-balance [font-stretch:88%] lg:text-[2.25rem]">
            <IconFermata v-if="waitingTotal" :size="34" class="text-secondary" />{{ headline }}
          </h1>
          <p data-test="start-day" class="m-0 mt-1.5 text-[0.9375rem] text-fg-muted">{{ dayLine }}</p>
        </div>
        <ClaudeAuthStatus />
      </header>

      <DayScore :sessions="sessions.withBots" :deliveries="allDelivered" :now="seconds" />

      <div class="grid min-w-0 items-start gap-x-10 gap-y-9 lg:grid-cols-2 lg:grid-rows-[auto_1fr] xl:grid-cols-3 xl:grid-rows-none">
        <div class="flex min-w-0 flex-col gap-9 lg:max-xl:row-span-2">
          <section data-test="start-with-you" aria-labelledby="with-you-title" :class="SECTION">
            <div :class="SECTION_HEAD">
              <h2 id="with-you-title" :class="SECTION_TITLE">Espera você</h2>
              <span v-if="waitingTotal" data-test="start-waiting-count" :class="SECTION_COUNT">{{ waitingTotal }}</span>
              <span class="flex-1" />
              <RouterLink v-if="waitingTotal" to="/inbox?aba=pede-voce" :class="LINK">Ver na Caixa</RouterLink>
            </div>
            <StartSessionRow v-for="session in waiting.slice(0, COLUMN_ROWS)" :key="session.session_id" data-test="start-waiting" :session="session" />
            <RouterLink v-if="items" data-test="start-waiting-items" to="/inbox?aba=pede-voce" class="flex min-w-0 items-center gap-3 border-b border-line px-1 py-3 text-fg no-underline hover:bg-panel focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary">
              <IconFermata :size="16" class="text-secondary" />
              <span class="text-[0.9375rem] leading-snug">{{ many(items, 'item de bot para responder', 'itens de bots para responder') }}</span>
            </RouterLink>
            <RouterLink v-if="waiting.length > COLUMN_ROWS" data-test="start-waiting-more" to="/inbox?aba=pede-voce" :class="[LINK, 'pt-3']">Mais {{ many(waiting.length - COLUMN_ROWS, 'conversa', 'conversas') }}</RouterLink>
            <p v-if="!waitingTotal" :class="EMPTY">Nada espera você agora.</p>
          </section>

          <section v-if="answered.length" data-test="start-answered" aria-labelledby="answered-title" :class="SECTION">
            <div :class="SECTION_HEAD">
              <h2 id="answered-title" :class="SECTION_TITLE">Já responderam</h2>
              <span data-test="start-answered-count" :class="SECTION_COUNT">{{ answered.length }}</span>
            </div>
            <StartSessionRow v-for="session in answeredShown" :key="session.session_id" data-test="start-answered-row" :session="session" />
            <RouterLink v-if="answered.length > answeredShown.length" data-test="start-answered-more" to="/sessions?estado=ja-responderam" :class="[LINK, 'pt-3']">Mais {{ many(answered.length - answeredShown.length, 'conversa', 'conversas') }}</RouterLink>
          </section>
        </div>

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
              <span class="mt-[0.1875rem] w-[2.375rem] shrink-0 text-[0.71875rem] text-fg-subtle tabular-nums">{{ formatTime(d.finished_at) }}</span>
              <span class="flex min-w-0 grow flex-col gap-1">
                <span class="line-clamp-2 text-[0.84375rem] leading-5 [overflow-wrap:anywhere]">{{ deliveryTitle(d) }}</span>
                <span class="flex min-w-0 items-center gap-1.5 text-xs text-fg-muted">
                  <ProjectMark :project-id="d.project_id" :size="16" />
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
