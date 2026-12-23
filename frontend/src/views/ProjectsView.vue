<script setup lang="ts">
import { computed, nextTick, ref, watch, type ComponentPublicInstance } from 'vue'
import { RouterLink } from 'vue-router'
import DisplayStateIcon from '../components/DisplayStateIcon.vue'
import IconFermata from '../components/icons/IconFermata.vue'
import { renameProject } from '../components/project/renameProject'
import { BTN, BTN_PRIMARY, FILTER_FIELD } from '../components/ui/buttonStyles'
import GroupHeader from '../components/ui/GroupHeader.vue'
import MoreMenu, { type MoreMenuItem } from '../components/ui/MoreMenu.vue'
import PageFrame from '../components/ui/PageFrame.vue'
import ProjectMark from '../components/ui/ProjectMark.vue'
import TextField from '../components/ui/TextField.vue'
import { errorMessage } from '../api/http'
import { isDiscarded } from '../conversation/marks'
import { needsYou } from '../conversation/needsYou'
import { useMinuteClock } from '../minuteClock'
import { activityText, isActiveToday, shortPath, staleDays } from '../projectsList'
import { changedCount, repoLabel, useGitStore } from '../stores/git'
import { useProjectsStore } from '../stores/projects'
import { useSessionsStore } from '../stores/sessions'
import { isWorking } from '../sessionState'
import type { Project } from '../types/api'
import { useUrlFilter } from '../urlFilter'

const projects = useProjectsStore()
const sessions = useSessionsStore()
const git = useGitStore()
const clock = useMinuteClock()
const now = computed(() => Math.floor(clock.value / 1000))
const query = useUrlFilter('busca')
const searchInput = ref<HTMLInputElement | null>(null)
const visibleProjects = computed(() => {
  const term = query.value.trim().toLocaleLowerCase('pt-BR')
  return projects.regular.filter(p => `${p.name} ${p.path}`.toLocaleLowerCase('pt-BR').includes(term))
})
const activity = computed(() => Object.fromEntries(projects.regular.map(project => {
  const list = sessions.forProject(project.id).filter(session => !isDiscarded(session))
  const running = list.filter(isWorking).length
  const open = list.filter(s => s.display_state !== 'finished').length
  // The same rule as the count of the Início: what stopped for the person, never an idle worker.
  const waiting = list.filter(s => s.display_state === 'waiting' && needsYou(s)).length
  const latest = Math.max(0, ...list.map(s => s.last_activity_at))
  return [project.id, { running, open, waiting, latest }]
})))
const noActivity = { running: 0, open: 0, waiting: 0, latest: 0 }
const activityOf = (project: Project) => activity.value[project.id] ?? noActivity

// What waits for the person comes first, then the newest activity; "active today" also counts open conversations.
// Until the conversations arrive every project would read "no activity" and sit in "Parados", then jump
// up: so the groups wait for them and the list is a single one meanwhile.
const liveGroups = computed(() => {
  if (!sessions.loaded) return [{ key: 'all', title: 'Projetos', projects: [...visibleProjects.value] }]
  const byRecent = [...visibleProjects.value].sort((a, b) =>
    Number(activityOf(b).waiting > 0) - Number(activityOf(a).waiting > 0) || activityOf(b).latest - activityOf(a).latest)
  const active = byRecent.filter(p => isActiveToday(activityOf(p).latest, activityOf(p).open, now.value))
  const idle = byRecent.filter(p => !active.includes(p))
  return [
    { key: 'active', title: 'Ativos hoje', projects: active },
    { key: 'idle', title: 'Parados', projects: idle },
  ]
})

// While a name is being edited, each row keeps its group and position: a row that jumped away under
// the field would take the focus with it. Projects that appear meanwhile fall back to the live order.
const frozen = ref<Map<number, { key: string; index: number }> | null>(null)
const groups = computed(() => {
  const live = liveGroups.value
  const places = frozen.value
  // A freeze taken in another mode (one list before the conversations loaded) no longer applies.
  if (!places || ![...places.values()].some(place => live.some(group => group.key === place.key))) return live.filter(group => group.projects.length)
  return live.map(group => ({
    ...group,
    projects: live
      .flatMap(g => g.projects.map(project => ({ project, key: places.get(project.id)?.key ?? g.key })))
      .filter(entry => entry.key === group.key)
      .map(entry => entry.project)
      .sort((a, b) => (places.get(a.id)?.index ?? Infinity) - (places.get(b.id)?.index ?? Infinity)),
  })).filter(group => group.projects.length)
})

// Folders that are gone have no repository to read; the rest loads once.
watch(() => projects.regular.map(p => `${p.id}:${p.available}`).join(), () => {
  projects.regular.filter(p => p.available).forEach(p => git.ensure(p.id))
}, { immediate: true })

const rootRepo = (project: Project) => {
  const repos = git.reposFor(project.id)
  return repos.find(r => r.rel_path === '.') ?? repos[0]
}
const branchOf = (project: Project) => {
  const repo = project.available ? rootRepo(project) : undefined
  return repo ? repoLabel(repo) : ''
}
const changedOf = (project: Project) => git.reposFor(project.id).reduce((sum, r) => sum + changedCount(r), 0)
const hasRepos = (project: Project) => project.available && git.reposFor(project.id).length > 0
const staleOf = (project: Project) => staleDays(changedOf(project), activityOf(project).latest, now.value)
function changesText(project: Project): string {
  if (!hasRepos(project)) return ''
  const changed = changedOf(project)
  if (!changed) return 'limpo'
  const stale = staleOf(project)
  if (stale !== null) return `${changed} há ${stale} dias`
  return `${changed} ${changed === 1 ? 'arquivo' : 'arquivos'}`
}
function remoteText(project: Project): string {
  if (!hasRepos(project)) return ''
  const repos = git.reposFor(project.id)
  const ahead = repos.reduce((sum, r) => sum + (r.ahead ?? 0), 0)
  const behind = repos.reduce((sum, r) => sum + (r.behind ?? 0), 0)
  return [ahead ? `${ahead} para enviar` : '', behind ? `${behind} para baixar` : ''].filter(Boolean).join(', ')
}
function openText(open: number): string {
  return `${open} ${open === 1 ? 'aberta' : 'abertas'}`
}

// One line above the list with the answer the person came for.
const lead = computed(() => {
  const total = projects.regular.length
  if (!total) return ''
  const waiting = projects.regular.filter(p => activityOf(p).waiting).length
  const running = projects.regular.filter(p => activityOf(p).running).length
  const parts = [waiting ? `${waiting} com conversa esperando você` : '', running ? `${running} com trabalho em andamento` : ''].filter(Boolean)
  return `${total} ${total === 1 ? 'projeto cadastrado' : 'projetos cadastrados'}${parts.length ? `, ${parts.join(' e ')}` : ''}.`
})

const actionItems: MoreMenuItem[] = [{ id: 'rename', label: 'Renomear' }]
function onAction(project: Project, id: string) {
  if (id === 'rename') void startRename(project)
}

// Wide, each fact is a column; narrow, the row is the name with its facts underneath, in as many lines as they need.
const COLUMNS = '@3xl:grid @3xl:grid-cols-[minmax(0,1.7fr)_minmax(0,1.15fr)_minmax(0,1fr)_minmax(0,1fr)_5.5rem_1.75rem] @3xl:items-center @3xl:gap-x-5'
// An empty fact takes no room in the narrow row and keeps its column in the wide one.
const FACT = 'min-w-0 empty:hidden @3xl:empty:block'

const editing = ref<number | null>(null)
const name = ref('')
const saving = ref(false)
const retrying = ref(false)
const error = ref('')
const field = ref<{ focus: () => void } | null>(null)
let renameTrigger: HTMLElement | null = null
const setField = (el: Element | ComponentPublicInstance | null) => { field.value = el as unknown as { focus: () => void } | null }

async function startRename(project: Project) {
  if (saving.value) return
  renameTrigger = document.querySelector<HTMLElement>(`[data-test="project-row"][data-project-id="${project.id}"] [data-test="project-actions"]`)
  frozen.value = new Map(liveGroups.value.flatMap(group => group.projects.map((p, index) => [p.id, { key: group.key, index }] as const)))
  editing.value = project.id
  name.value = project.name
  error.value = ''
  await nextTick()
  field.value?.focus()
  if (document.activeElement instanceof HTMLInputElement) document.activeElement.select()
}

async function cancelRename() {
  if (saving.value) return
  editing.value = null
  frozen.value = null
  error.value = ''
  await nextTick()
  if (renameTrigger?.isConnected) renameTrigger.focus()
  else searchInput.value?.focus()
}

async function saveRename() {
  if (saving.value || editing.value === null) return
  const trimmed = name.value.trim()
  if (!trimmed) {
    error.value = 'O nome não pode ficar vazio.'
    return
  }
  if (trimmed.length > 100) {
    error.value = 'Use até 100 caracteres no nome.'
    return
  }
  saving.value = true
  error.value = ''
  try {
    await renameProject(editing.value, trimmed)
    saving.value = false
    await cancelRename()
  } catch (e) {
    error.value = errorMessage(e)
  } finally {
    saving.value = false
  }
}

async function retry() {
  if (retrying.value) return
  retrying.value = true
  try { await projects.load() }
  catch { /* The shared store displays the load error. */ }
  finally { retrying.value = false }
}
</script>

<template>
  <PageFrame title="Projetos" :lead="lead">
    <template #actions>
      <RouterLink to="/projects/new" :class="BTN_PRIMARY">Novo projeto</RouterLink>
    </template>

    <div v-if="projects.loadError" role="alert" class="mb-5 flex flex-wrap items-center gap-3 text-sm text-diff-del-fg">
      <span>Não foi possível carregar os projetos. {{ projects.loadError }}</span>
      <button type="button" data-test="retry-projects" :class="BTN" :disabled="retrying" @click="retry">{{ retrying ? 'Carregando…' : 'Tentar novamente' }}</button>
    </div>
    <div v-if="!projects.loaded && !projects.regular.length" class="page-skeleton" role="status">
      <span class="sr-only">Carregando projetos…</span><span /><span /><span />
    </div>
    <div v-else-if="projects.loaded && !projects.regular.length && !projects.loadError" class="page-empty">
      <strong>Nenhum projeto cadastrado</strong>
      Um projeto é uma pasta desta máquina. Escolha a primeira em Novo projeto e as conversas passam a trabalhar nela.
    </div>
    <template v-if="projects.regular.length">
      <label class="mb-5 block sm:max-w-sm">
        <span class="sr-only">Buscar projetos por nome ou caminho</span>
        <input ref="searchInput" v-model="query" data-test="project-search" type="search" placeholder="Buscar por nome ou caminho" autocomplete="off" :class="[FILTER_FIELD, 'w-full']" />
      </label>
      <p v-if="!visibleProjects.length" role="status" class="page-empty">Nenhum projeto encontrado. Tente outro nome ou caminho.</p>
      <div v-else class="@container">
        <div role="table" aria-label="Projetos cadastrados">
          <!-- Narrow, the facts say what they are by themselves; the names of the columns stay for a screen reader. -->
          <div role="row" :class="[COLUMNS, 'sr-only @3xl:not-sr-only @3xl:min-h-8 text-xs text-fg-muted']">
            <span role="columnheader">Projeto</span>
            <span role="columnheader">Conversas</span>
            <span role="columnheader">Branch</span>
            <span role="columnheader">Alterações</span>
            <span role="columnheader">Atividade</span>
            <span role="columnheader"><span class="sr-only">Ações</span></span>
          </div>
          <div v-for="(group, index) in groups" :key="group.key" role="rowgroup" data-test="project-group" :data-group="group.key" :class="{ 'mt-7': index }">
            <div v-if="group.key !== 'all'" role="row"><div role="cell"><GroupHeader :title="group.title" :count="group.projects.length" /></div></div>
            <div
              v-for="project in group.projects"
              :key="project.id"
              role="row"
              data-test="project-row"
              :data-project-id="project.id"
              :class="[COLUMNS, 'relative border-b border-line py-3 text-[0.8125rem] text-fg-muted hover:bg-panel @3xl:min-h-16 @3xl:py-2']"
            >
              <div role="cell" class="flex min-w-0 items-center gap-3 pr-12 @3xl:pr-0">
                <ProjectMark :project-id="project.id" :size="36" />
                <div class="min-w-0">
                  <!-- The link covers the whole row; what can be pressed besides it stands above. -->
                  <RouterLink
                    :to="{ name: 'project', params: { id: project.id } }"
                    :title="project.path"
                    class="block truncate text-[0.9375rem] font-semibold text-fg no-underline after:absolute after:inset-0 after:rounded-lg hover:underline focus-visible:outline-0 focus-visible:after:outline-2 focus-visible:after:-outline-offset-2 focus-visible:after:outline-primary"
                    :class="{ 'after:hidden': editing === project.id }"
                  >{{ project.name }}</RouterLink>
                  <span data-test="project-path" class="block truncate font-mono text-xs text-fg-subtle">{{ shortPath(project.path) }}</span>
                  <p v-if="!project.available" class="m-0 text-xs text-warning-soft">Pasta indisponível</p>
                </div>
              </div>
              <div role="presentation" class="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 pl-12 @3xl:contents">
                <div role="cell" class="flex min-w-0 flex-wrap items-center gap-x-4 gap-y-0.5 @3xl:flex-col @3xl:items-start" :class="{ 'hidden @3xl:flex': !activityOf(project).latest && !activityOf(project).open }">
                  <span v-if="activityOf(project).waiting" data-test="project-waiting" class="flex items-center gap-1.5 font-semibold text-secondary">
                    <IconFermata :size="14" />{{ activityOf(project).waiting }} {{ activityOf(project).waiting === 1 ? 'espera você' : 'esperam você' }}
                  </span>
                  <span data-test="project-conversations" class="flex min-w-0 items-center gap-1.5">
                    <template v-if="activityOf(project).running">
                      <DisplayStateIcon display="running" />
                      <span class="min-w-0"><span class="text-ok">{{ activityOf(project).running }} em execução</span>{{ activityOf(project).open ? `, ${openText(activityOf(project).open)}` : '' }}</span>
                    </template>
                    <span v-else-if="activityOf(project).open">{{ openText(activityOf(project).open) }}</span>
                    <span v-else-if="activityOf(project).latest" class="text-fg-subtle">nenhuma aberta</span>
                  </span>
                </div>
                <span role="cell" data-test="project-branch" :title="branchOf(project) || undefined" :class="[FACT, 'max-w-full truncate font-mono text-xs']">{{ branchOf(project) }}</span>
                <div role="cell" class="flex min-w-0 flex-wrap gap-x-4 gap-y-0.5 tabular-nums @3xl:flex-col" :class="{ 'hidden @3xl:flex': !hasRepos(project) }">
                  <span data-test="project-changes" :class="staleOf(project) !== null && hasRepos(project) ? 'text-warning-soft' : changedOf(project) ? 'text-fg-muted' : 'text-fg-subtle'">{{ changesText(project) }}</span>
                  <span v-if="remoteText(project)" data-test="project-remote" class="text-info-soft">{{ remoteText(project) }}</span>
                </div>
                <span role="cell" data-test="project-activity" class="whitespace-nowrap text-fg-subtle tabular-nums">{{ activityText(activityOf(project).latest, now) }}</span>
              </div>
              <span role="cell" class="absolute top-3 right-0 z-10 flex @3xl:static"><MoreMenu data-test="project-actions" :label="`Ações de ${project.name}`" :items="actionItems" :disabled="saving || editing === project.id" @select="onAction(project, $event)" /></span>
              <form
                v-if="editing === project.id"
                class="relative z-10 mt-3 mb-2 flex flex-wrap items-end gap-2 @3xl:col-span-full @3xl:mt-1 @3xl:ml-12 @3xl:max-w-xl"
                :aria-label="`Renomear ${project.name}`"
                @submit.prevent="saveRename"
                @keydown.esc.prevent="cancelRename"
              >
                <TextField :ref="setField" v-model="name" class="grow basis-60" label="Nome do projeto" :max="100" :disabled="saving" :error="error" />
                <div class="flex gap-2" :class="{ 'self-center': error }">
                  <button type="submit" :class="BTN" :disabled="saving">{{ saving ? 'Salvando…' : 'Salvar' }}</button>
                  <button type="button" :class="BTN" :disabled="saving" @click="cancelRename">Cancelar</button>
                </div>
              </form>
            </div>
          </div>
        </div>
      </div>
    </template>
  </PageFrame>
</template>
