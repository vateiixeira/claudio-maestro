<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import type { RouteLocationRaw } from 'vue-router'
import ConversationRow from '../conversation/ConversationRow.vue'
import DisplayStateIcon from '../DisplayStateIcon.vue'
import { removeGroup } from '../groups/removeGroup'
import IconPlus from '../icons/IconPlus.vue'
import { BTN, BTN_QUIET, FILTER_FIELD } from '../ui/buttonStyles'
import FilterChip from '../ui/FilterChip.vue'
import TextField from '../ui/TextField.vue'
import { errorMessage } from '../../api/http'
import { isDiscarded } from '../../conversation/marks'
import { isRestingWorker, waitsForYou } from '../../conversation/needsYou'
import { groupOptionLabel, sortGroups } from '../../groupList'
import { useGroupsStore } from '../../stores/groups'
import { useNewConversationStore } from '../../stores/newConversation'
import { useNoticeStore } from '../../stores/notice'
import { useProjectsStore } from '../../stores/projects'
import { useSessionsStore } from '../../stores/sessions'
import type { Session } from '../../types/api'
import { isWorking } from '../../sessionState'
import { useUrlFilter } from '../../urlFilter'

const props = withDefaults(defineProps<{
  projectId: number
  available: boolean
  rowTarget?: (sessionId: string) => RouteLocationRaw | undefined
  activeId?: string | null
  loading?: boolean
  loadError?: string | null
}>(), { loading: false, loadError: null })
const emit = defineEmits<{ error: [message: string]; retry: [] }>()
const sessions = useSessionsStore()
const groups = useGroupsStore()
const projects = useProjectsStore()
const newConversation = useNewConversationStore()
const notices = useNoticeStore()
// The filters live in the address, so a reload, "back" and a copied link keep them; another project starts without any.
const query = useUrlFilter('busca')
const groupInAddress = useUrlFilter('agrupador', '', value => value === 'sem' || /^\d+$/.test(value))
const groupFilter = computed({
  get: () => groupInAddress.value === '' ? 'all' : groupInAddress.value === 'sem' ? 'none' : groupInAddress.value,
  set: value => { groupInAddress.value = value === 'all' ? '' : value === 'none' ? 'sem' : value },
})
type StateFilter = 'open' | 'finished' | 'all'
const STATE_IN_ADDRESS: Record<string, StateFilter> = { finalizadas: 'finished', todas: 'all' }
const stateInAddress = useUrlFilter('estado', '', value => value in STATE_IN_ADDRESS)
const stateFilter = computed<StateFilter>({
  get: () => STATE_IN_ADDRESS[stateInAddress.value] ?? 'open',
  set: value => { stateInAddress.value = Object.keys(STATE_IN_ADDRESS).find(key => STATE_IN_ADDRESS[key] === value) ?? '' },
})
const allSessions = computed(() => sessions.all.filter(session => !isDiscarded(session)))
const selectedGroup = computed(() => groups.groups.find(group => String(group.id) === groupFilter.value))
// The group in use is always an option, even when the address brings one that has nothing of this project.
const visibleGroups = computed(() => {
  const visible = groups.visibleIn(props.projectId, allSessions.value)
  const own = selectedGroup.value
  return sortGroups(own && !visible.includes(own) ? [...visible, own] : visible, allSessions.value)
})
const groupIds = computed(() => new Set(visibleGroups.value.map(group => group.id)))
const normalize = (value: string) => value.normalize('NFD').replace(/\p{Diacritic}/gu, '').toLocaleLowerCase('pt-BR')
const matching = computed(() => {
  const unique = new Map<string, Session>()
  const term = normalize(query.value.trim())
  for (const session of allSessions.value) {
    const belongs = session.project_id === props.projectId || (session.group_id != null && groupIds.value.has(session.group_id))
    if (!belongs) continue
    if (groupFilter.value === 'none' && (session.project_id !== props.projectId || (session.group_id != null && groupIds.value.has(session.group_id)))) continue
    if (selectedGroup.value && session.group_id !== selectedGroup.value.id) continue
    if (term && !normalize(`${session.title} ${session.digest_short ?? ''}`).includes(term)) continue
    unique.set(session.session_id, session)
  }
  return [...unique.values()].sort((a, b) => b.last_activity_at - a.last_activity_at || b.created_at - a.created_at || a.session_id.localeCompare(b.session_id))
})
const openCount = computed(() => matching.value.filter(session => session.display_state !== 'finished').length)
const filtered = computed(() => matching.value.filter(session => stateFilter.value === 'all' || (session.display_state === 'finished') === (stateFilter.value === 'finished')))
type SectionId = 'waiting' | 'running' | 'answered' | 'recent'
const SECTION_ORDER: SectionId[] = ['waiting', 'running', 'answered', 'recent']
const SECTION_TITLES: Record<SectionId, string> = { waiting: 'Espera você', running: 'Em execução', answered: 'Já responderam', recent: 'Recentes' }
const SECTION_ICONS = { waiting: 'waiting', running: 'running', answered: 'waiting', recent: 'finished' } as const
// What waits for you comes first, by the one rule of the app. The ones that only answered have a list of their own.
const sections = computed(() => {
  const buckets: Record<SectionId, Session[]> = { waiting: [], running: [], answered: [], recent: [] }
  for (const session of filtered.value) {
    const bucket: SectionId = session.display_state === 'finished' || isRestingWorker(session) ? 'recent' : waitsForYou(session) ? 'waiting' : isWorking(session) ? 'running' : 'answered'
    buckets[bucket].push(session)
  }
  return SECTION_ORDER
    .map(id => ({ id, title: SECTION_TITLES[id], icon: SECTION_ICONS[id], sessions: buckets[id] }))
    .filter(section => section.sessions.length)
})
const STATE_FILTERS = [
  { id: 'open', label: 'Em aberto' },
  { id: 'finished', label: 'Finalizadas' },
  { id: 'all', label: 'Todas' },
] as const
const filtering = computed(() => query.value.trim() !== '' || groupFilter.value !== 'all')
const emptyText = computed(() => {
  if (query.value.trim()) return 'Nenhuma conversa corresponde à busca.'
  if (stateFilter.value === 'finished') return filtering.value ? 'Nenhuma conversa finalizada neste agrupador.' : 'Nenhuma conversa finalizada neste projeto.'
  if (filtering.value) return stateFilter.value === 'open' ? 'Nenhuma conversa em aberto neste agrupador.' : 'Nenhuma conversa neste agrupador.'
  return stateFilter.value === 'open' ? 'Nenhuma conversa em aberto. Comece uma em Nova conversa.' : 'Nenhuma conversa ainda. Comece a primeira em Nova conversa.'
})
function clearFilters() {
  query.value = ''
  groupFilter.value = 'all'
}

const editing = ref<'create' | 'rename' | null>(null)
const name = ref('')
const nameInput = ref<InstanceType<typeof TextField> | null>(null)
const groupSelect = ref<HTMLSelectElement | null>(null)
const createButton = ref<HTMLButtonElement | null>(null)
const renameButton = ref<HTMLButtonElement | null>(null)
const editError = ref<string | null>(null)
const busy = ref(false)
let generation = 0
function resetEditing() {
  generation++
  editing.value = null
  editError.value = null
  busy.value = false
}
watch(() => props.projectId, resetEditing)
watch(groupFilter, resetEditing)
// A group that no longer exists (removed here or elsewhere) leaves the filter. Before the list arrives nothing is known.
watch(() => groups.loaded && !['all', 'none'].includes(groupFilter.value) && !selectedGroup.value, gone => {
  if (gone) groupFilter.value = 'all'
}, { immediate: true })
onBeforeUnmount(() => { generation++ })
async function startEdit(mode: 'create' | 'rename') {
  resetEditing()
  editing.value = mode
  name.value = mode === 'rename' ? selectedGroup.value?.name ?? '' : ''
  await nextTick()
  nameInput.value?.focus()
  if (mode === 'rename' && document.activeElement instanceof HTMLInputElement) document.activeElement.select()
}
async function cancelEdit() {
  const mode = editing.value
  resetEditing()
  await nextTick()
  if (mode === 'rename') renameButton.value?.focus()
  else createButton.value?.focus()
}
async function saveGroup() {
  if (busy.value || !name.value.trim() || !editing.value) return
  const mine = generation
  const projectId = props.projectId
  const groupId = selectedGroup.value?.id
  const previous = selectedGroup.value?.name
  const mode = editing.value
  if (mode === 'rename' && groupId === undefined) return
  busy.value = true
  editError.value = null
  try {
    const group = mode === 'create' ? await groups.create(projectId, name.value.trim()) : await groups.rename(groupId!, name.value.trim())
    if (mine !== generation) return
    if (mode === 'rename' && previous !== undefined && previous !== group.name) {
      notices.show('Nome do agrupador atualizado.', { label: 'Desfazer', run: () => undoRename(group.id, previous) })
    }
    editing.value = null
    groupFilter.value = String(group.id)
    await nextTick()
    if (props.projectId === projectId && groupFilter.value === String(group.id)) groupSelect.value?.focus()
  } catch (error) {
    if (mine !== generation) return
    editError.value = errorMessage(error)
  } finally {
    if (mine === generation) busy.value = false
  }
}
async function undoRename(id: number, previous: string) {
  try { await groups.rename(id, previous) }
  catch (error) { notices.show(`O nome anterior não voltou. ${errorMessage(error)}`) }
}
// Removing only releases the conversations, so it happens at once and the notice offers to undo it.
async function remove() {
  const group = selectedGroup.value
  if (!group || busy.value) return
  resetEditing()
  const projectId = props.projectId
  busy.value = true
  try {
    await removeGroup(group)
    if (props.projectId !== projectId) return
    groupFilter.value = 'all'
    await nextTick()
    groupSelect.value?.focus()
  } catch (error) {
    if (props.projectId === projectId) editError.value = errorMessage(error)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <section data-test="project-conversations" aria-label="Conversas do projeto" class="flex min-w-0 flex-col gap-5">
    <!-- It measures its own pane: beside a conversation it is narrow on a wide screen too. -->
    <div class="@container flex min-w-0 flex-col gap-3">
      <div data-test="conversation-filters" class="flex min-w-0 flex-col gap-3 @3xl:flex-row @3xl:flex-wrap @3xl:items-center">
        <div role="group" aria-label="Estado das conversas" class="flex min-w-0 flex-wrap items-center gap-2">
          <FilterChip v-for="filter in STATE_FILTERS" :key="filter.id" :data-test="`filter-${filter.id}`" :label="filter.label" :count="filter.id === 'open' ? openCount : undefined" :pressed="stateFilter === filter.id" @toggle="stateFilter = filter.id" />
        </div>
        <input v-model="query" data-test="conversation-search" type="search" aria-label="Buscar nas conversas do projeto" placeholder="Buscar neste projeto" autocomplete="off" :class="[FILTER_FIELD, 'w-full @3xl:order-last @3xl:ml-auto @3xl:w-60']" />
        <div class="flex min-w-0 items-center gap-2">
          <label class="flex min-w-0 grow items-center gap-2 text-sm text-fg-muted">
            <span class="shrink-0">Agrupador</span>
            <select ref="groupSelect" v-model="groupFilter" data-test="conversation-group-filter" aria-label="Agrupador" :class="[FILTER_FIELD, 'grow cursor-pointer px-2 @3xl:max-w-56']">
              <option value="all">Todos</option>
              <option value="none">Sem agrupador</option>
              <option v-for="group in visibleGroups" :key="group.id" :value="String(group.id)">{{ groupOptionLabel(group, projectId, projects.projects) }}</option>
            </select>
          </label>
          <button v-if="!editing" ref="createButton" type="button" data-test="group-new" :class="BTN_QUIET" @click="startEdit('create')"><IconPlus :size="14" />Criar agrupador</button>
        </div>
      </div>

      <div v-if="selectedGroup && editing !== 'rename'" data-test="selected-group-actions" class="flex min-w-0 flex-wrap items-center gap-x-1 gap-y-1 border-l-2 border-line-strong pl-3">
        <span class="mr-auto min-w-0 truncate font-semibold text-fg">{{ selectedGroup.name }}</span>
        <button type="button" data-test="group-new-session" :disabled="!available" :class="BTN_QUIET" @click="newConversation.open(projectId, selectedGroup.id)">Nova conversa no agrupador</button>
        <button ref="renameButton" type="button" data-test="group-rename" :class="BTN_QUIET" @click="startEdit('rename')">Renomear</button>
        <button type="button" data-test="group-remove" :disabled="busy" :class="BTN_QUIET" @click="remove">Remover</button>
      </div>
      <form v-if="editing" data-test="group-name-form" class="flex max-w-xl flex-wrap items-end gap-2" @submit.prevent="saveGroup" @keydown.esc.prevent="cancelEdit">
        <TextField ref="nameInput" v-model="name" class="grow basis-56" :label="editing === 'create' ? 'Nome do agrupador' : 'Novo nome do agrupador'" placeholder="Um trabalho, um assunto" :max="80" :disabled="busy" test="group-name-input" />
        <div class="flex gap-2">
          <button type="submit" data-test="group-save" :disabled="busy || !name.trim()" :class="BTN">{{ busy ? 'Salvando…' : 'Salvar' }}</button>
          <button type="button" :class="BTN_QUIET" @click="cancelEdit">Cancelar</button>
        </div>
      </form>
      <p v-if="editError" role="alert" class="m-0 text-sm text-diff-del-fg">{{ editError }}</p>
    </div>

    <div v-if="loadError" role="alert" class="flex flex-wrap items-center gap-2 text-sm text-diff-del-fg">
      <span>{{ loadError }}</span>
      <button type="button" data-test="conversations-retry" :disabled="loading" :class="BTN" @click="emit('retry')">Tentar novamente</button>
    </div>
    <p v-if="loading && !filtered.length" data-test="conversations-loading" role="status" class="m-0 text-sm text-fg-muted">Carregando conversas…</p>
    <section v-for="section in sections" :key="section.id" data-test="conversation-section" :data-section="section.id" :aria-labelledby="`conversations-${projectId}-${section.id}`" class="min-w-0">
      <div class="flex min-h-10 items-center gap-2 border-b border-line-strong">
        <h2 :id="`conversations-${projectId}-${section.id}`" data-test="conversation-section-title" class="m-0 flex items-center gap-2 text-[0.9375rem] font-semibold text-fg"><DisplayStateIcon :display="section.icon" :quiet="section.id === 'answered'" :size="14" />{{ section.title }}</h2>
        <span data-test="conversation-section-count" class="text-[0.8125rem] text-fg-subtle tabular-nums">{{ section.sessions.length }}</span>
      </div>
      <ConversationRow v-for="session in section.sessions" :key="session.session_id" :session="session" :project-context-id="projectId" :to="rowTarget?.(session.session_id)" :active="activeId === session.session_id" @error="emit('error', $event)" />
    </section>
    <div v-if="!loading && !loadError && !filtered.length" class="flex flex-wrap items-center gap-x-3 gap-y-2 py-4 text-sm text-fg-muted">
      <p data-test="conversations-empty" class="m-0">{{ emptyText }}</p>
      <button v-if="filtering" type="button" data-test="conversations-clear" :class="BTN" @click="clearFilters">Limpar filtros</button>
    </div>
  </section>
</template>
