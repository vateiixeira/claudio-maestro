<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { RouterLink } from 'vue-router'
import ConversationRow from '../components/conversation/ConversationRow.vue'
import DisplayStateIcon from '../components/DisplayStateIcon.vue'
import LoadStatus from '../components/LoadStatus.vue'
import IconPlus from '../components/icons/IconPlus.vue'
import FilterChip from '../components/ui/FilterChip.vue'
import PageFrame from '../components/ui/PageFrame.vue'
import { BTN, BTN_QUIET, ERROR, FILTER_FIELD, LINK } from '../components/ui/buttonStyles'
import { groupByDate, matchesConversationsState, type ConversationsState } from '../conversationList'
import { sortGroups } from '../groupList'
import { useLoadState } from '../loadState'
import { useGitStore } from '../stores/git'
import { useGroupsStore } from '../stores/groups'
import { useNewConversationStore } from '../stores/newConversation'
import { useProjectsStore } from '../stores/projects'
import { useSessionsStore } from '../stores/sessions'
import { useWaitingItems } from '../shellNav'
import type { Session } from '../types/api'
import { useUrlFilter } from '../urlFilter'

const PAGE = 100
// The states with a chip. The rest sit in the "Mais filtros" select.
const CHIPS: { id: ConversationsState; label: string }[] = [
  { id: 'todas', label: 'Todas' },
  { id: 'espera-voce', label: 'Espera você' },
  { id: 'em-execucao', label: 'Em execução' },
  { id: 'ja-responderam', label: 'Já responderam' },
  { id: 'nao-lidas', label: 'Não lidas' },
  { id: 'finalizadas', label: 'Finalizadas' },
]
const MORE_FILTERS: { id: ConversationsState; label: string }[] = [
  { id: 'ativas', label: 'Ativas' },
  { id: 'em-espera', label: 'Em espera' },
  { id: 'bloqueadas', label: 'Bloqueadas' },
  { id: 'para-revisar', label: 'Para revisar' },
  { id: 'prioridade', label: 'Prioridade' },
  { id: 'descartadas', label: 'Descartadas' },
]
const STATES = [...CHIPS, ...MORE_FILTERS]

const sessions = useSessionsStore()
const projects = useProjectsStore()
const git = useGitStore()
const groupStore = useGroupsStore()
const loadState = useLoadState()
const newConversation = useNewConversationStore()

// Every filter lives in the address: a reload, the back button and a copied link keep it.
const stateFilter = useUrlFilter('estado', 'todas', (v) => STATES.some((s) => s.id === v))
const state = computed(() => stateFilter.value as ConversationsState)
const search = useUrlFilter('busca')
const projectFilter = useUrlFilter('projeto', '', (id) => !projects.loaded || projects.byId(Number(id)) !== undefined)
const groupInUrl = useUrlFilter('agrupador')

// The select shows "Mais filtros" (empty) while a chip, or no state at all, is the one in use.
const moreFilter = computed({
  get: () => (MORE_FILTERS.some((f) => f.id === state.value) ? state.value : ''),
  set: (value: string) => { stateFilter.value = value || 'todas' },
})
// Changing the project also drops the group filter, since the visible groups change with the project.
const projectId = computed({
  get: () => projectFilter.value,
  set: (value: string) => {
    projectFilter.value = value
    groupInUrl.value = ''
  },
})

const projectGroups = computed(() => {
  if (!projectId.value) return []
  return sortGroups(groupStore.visibleIn(Number(projectId.value), sessions.all), sessions.all)
})
// '' = all, 'sem' = loose ones, else a group shown in the chosen project (any other id counts as '').
const groupFilter = computed({
  get: () => {
    const v = groupInUrl.value
    if (v === 'sem') return v
    return projectGroups.value.some((g) => String(g.id) === v) ? v : ''
  },
  set: (value: string) => { groupInUrl.value = value },
})

const isFiltered = computed(() => state.value !== 'todas' || projectId.value !== '' || groupFilter.value !== '' || search.value.trim() !== '')
function clearFilters() {
  stateFilter.value = 'todas'
  projectId.value = ''
  search.value = ''
}

const error = ref<string | null>(null)
const limit = ref(PAGE)
watch([state, projectId, groupFilter, search], () => { limit.value = PAGE })

// This list is of the projects' conversations. What stopped is the exception: it is a count the whole app shows, so the ones of
// the bots are in it too and the number is the same as in the Caixa and in the Início.
const WITH_BOTS: ConversationsState[] = ['espera-voce', 'ja-responderam']
const matchesState = (s: Session, id: ConversationsState) => (!s.bot || WITH_BOTS.includes(id)) && matchesConversationsState(s, id)
const waitingItems = useWaitingItems()

// The project and group in force, before the state and the search: the scope the counts are taken in.
const inScope = computed(() => sessions.withBots.filter((s) => {
  if (projectId.value && s.project_id !== Number(projectId.value)) return false
  if (groupFilter.value === 'sem' && s.group_id != null) return false
  if (groupFilter.value && groupFilter.value !== 'sem' && String(s.group_id) !== groupFilter.value) return false
  return true
}))
const counts = computed(() => Object.fromEntries(
  STATES.map(({ id }) => [id, inScope.value.filter((s) => matchesState(s, id)).length]),
) as Record<ConversationsState, number>)
const filtered = computed(() => {
  const q = search.value.trim().toLocaleLowerCase('pt-BR')
  return inScope.value.filter((s) => {
    if (!matchesState(s, state.value)) return false
    if (!q) return true
    const groupName = s.group_id != null ? groupStore.byId(s.group_id)?.name ?? '' : ''
    return s.title.toLocaleLowerCase('pt-BR').includes(q) || groupName.toLocaleLowerCase('pt-BR').includes(q)
  })
})
const dateGroups = computed(() => {
  const now = new Date()
  // The count is of the whole group, not of the part shown before "Mostrar mais".
  const totals = new Map(groupByDate(filtered.value, now, true).map((g) => [g.label, g.sessions.length]))
  return groupByDate(filtered.value.slice(0, limit.value), now, true).map((g) => ({ ...g, count: totals.get(g.label) ?? g.sessions.length }))
})
watch(() => projects.projects.map((p) => p.id), (ids) => ids.forEach((id) => git.ensure(id)), { immediate: true })

// On a phone the states scroll sideways: the chosen one is never left outside, even when the counts make them wider.
const chips = ref<HTMLElement | null>(null)
function showChip() {
  void nextTick(() => chips.value?.querySelector('[aria-pressed="true"]')?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' }))
}
onMounted(showChip)
watch([state, counts], showChip)
</script>

<template>
  <PageFrame title="Conversas">
    <template #actions>
      <button type="button" data-test="conversations-new" aria-keyshortcuts="C" :class="BTN" @click="newConversation.open(projectId ? Number(projectId) : null)"><IconPlus :size="14" />Nova conversa<kbd aria-hidden="true" class="rounded-sm border border-line-strong px-1.5 py-px text-xs font-normal text-fg-muted pointer-coarse:hidden">C</kbd></button>
    </template>
    <div class="flex flex-col gap-5">
      <!-- On a phone the states are one line that scrolls sideways, up to the edges of the screen. -->
      <div ref="chips" role="group" aria-label="Filtrar por estado" class="flex items-center gap-2 max-sm:-mx-4 max-sm:overflow-x-auto max-sm:px-4 max-sm:py-1 max-sm:[scrollbar-width:none] sm:flex-wrap">
        <FilterChip
          v-for="c in CHIPS" :key="c.id" class="shrink-0" data-test="conversations-chip" :data-state="c.id"
          :label="c.label" :count="counts[c.id]" :pressed="state === c.id"
          @toggle="stateFilter = c.id"
        >
          <template v-if="c.id === 'em-execucao'" #icon><DisplayStateIcon display="running" :none="counts['em-execucao'] === 0" /></template>
          <template v-else-if="c.id === 'espera-voce'" #icon><DisplayStateIcon display="waiting" :none="counts['espera-voce'] === 0" /></template>
          <template v-else-if="c.id === 'ja-responderam'" #icon><DisplayStateIcon display="waiting" quiet /></template>
          <template v-else-if="c.id === 'nao-lidas'" #icon><span class="size-[0.4375rem] shrink-0 rounded-full bg-info" aria-hidden="true" /></template>
          <template v-else-if="c.id === 'finalizadas'" #icon><DisplayStateIcon display="finished" /></template>
        </FilterChip>
      </div>
      <div class="grid grid-cols-2 items-end gap-3 sm:flex sm:flex-wrap">
        <div class="col-span-2 flex min-w-0 flex-col gap-1">
          <label for="conversations-search" class="text-[0.8125rem] text-fg-muted">Buscar</label>
          <input id="conversations-search" v-model="search" name="conversations-search" data-test="conversations-search" type="search" placeholder="Título ou agrupador" :class="[FILTER_FIELD, 'w-full sm:w-64']" />
        </div>
        <div class="flex min-w-0 flex-col gap-1">
          <label for="conversations-project" class="text-[0.8125rem] text-fg-muted">Projeto</label>
          <select id="conversations-project" v-model="projectId" name="conversations-project" data-test="conversations-project" :class="[FILTER_FIELD, 'w-full sm:w-52']">
            <option value="">Todos os projetos</option>
            <option v-for="p in projects.projects" :key="p.id" :value="String(p.id)">{{ p.name }}</option>
          </select>
        </div>
        <div v-if="projectGroups.length" class="flex min-w-0 flex-col gap-1">
          <label for="conversations-group" class="text-[0.8125rem] text-fg-muted">Agrupador</label>
          <select id="conversations-group" v-model="groupFilter" name="conversations-group" data-test="conversations-group" :class="[FILTER_FIELD, 'w-full sm:w-52']">
            <option value="">Todos os agrupadores</option>
            <option value="sem">Sem agrupador</option>
            <option v-for="g in projectGroups" :key="g.id" :value="String(g.id)">{{ g.name }}</option>
          </select>
        </div>
        <div class="flex min-w-0 flex-col gap-1">
          <label for="conversations-state" class="text-[0.8125rem] text-fg-muted">Mais filtros</label>
          <select id="conversations-state" v-model="moreFilter" name="conversations-state" data-test="conversations-state" :class="[FILTER_FIELD, 'w-full sm:w-44']">
            <option value="">Nenhum</option>
            <option v-for="f in MORE_FILTERS" :key="f.id" :value="f.id">{{ f.label }} ({{ counts[f.id] }})</option>
          </select>
        </div>
        <button v-if="isFiltered" type="button" data-test="conversations-clear" :class="BTN_QUIET" @click="clearFilters">Limpar filtros</button>
      </div>
      <p v-if="state === 'espera-voce' && waitingItems" data-test="conversations-items" class="m-0 text-sm text-fg-muted">
        Esta lista é só de conversas. <RouterLink to="/inbox?aba=pede-voce" :class="LINK">{{ waitingItems === 1 ? 'Mais 1 item de bot espera você na Caixa' : `Mais ${waitingItems} itens de bots esperam você na Caixa` }}</RouterLink>
      </p>
      <p v-if="error" role="alert" :class="ERROR">{{ error }}</p>
      <LoadStatus v-if="loadState !== 'ready'" :state="loadState" />
      <div v-else-if="dateGroups.length === 0" data-test="empty" class="py-8 text-sm text-fg-muted">
        <p class="m-0 text-base font-semibold text-fg">{{ isFiltered ? 'Nenhuma conversa com estes filtros.' : 'Nenhuma conversa ainda.' }}</p>
        <p class="m-0 mt-1 max-w-prose leading-relaxed">{{ isFiltered ? 'Mude a busca, o estado ou o projeto, ou limpe os filtros para ver todas.' : 'Comece uma em "Nova conversa". Ela aparece aqui, com o que está fazendo e o que espera de você.' }}</p>
      </div>
      <template v-else>
        <section v-for="group in dateGroups" :key="group.label" :aria-label="group.label" class="flex flex-col">
          <div data-test="conversations-columns" class="flex min-h-9 items-end gap-2 border-b border-line-strong pb-1.5">
            <h2 data-test="date-group" class="m-0 text-base font-semibold">{{ group.label }}</h2>
            <span data-test="date-group-count" class="text-[0.8125rem] text-fg-subtle tabular-nums">{{ group.count }}</span>
          </div>
          <ConversationRow v-for="s in group.sessions" :key="s.session_id" :session="s" discardable @error="error = $event" />
        </section>
      </template>
      <button v-if="loadState === 'ready' && filtered.length > limit" type="button" data-test="show-more" :class="[BTN, 'self-center']" @click="limit += PAGE">Mostrar mais</button>
    </div>
  </PageFrame>
</template>
