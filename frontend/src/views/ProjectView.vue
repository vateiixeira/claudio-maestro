<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import IconAlert from '../components/icons/IconAlert.vue'
import BranchLabel from '../components/git/BranchLabel.vue'
import IconPlus from '../components/icons/IconPlus.vue'
import ProjectConversations from '../components/project/ProjectConversations.vue'
import ProjectLookButton from '../components/project/ProjectLookButton.vue'
import { renameProject } from '../components/project/renameProject'
import { BTN, BTN_DANGER, BTN_PRIMARY, ERROR, LINK } from '../components/ui/buttonStyles'
import MobileNavigationButton from '../components/ui/MobileNavigationButton.vue'
import ProjectMark from '../components/ui/ProjectMark.vue'
import TextField from '../components/ui/TextField.vue'
import SplitDivider from '../components/SplitDivider.vue'
import ConversationView from './ConversationView.vue'
import GitPanel from '../components/git/GitPanel.vue'
import MoreMenu, { type MoreMenuItem } from '../components/ui/MoreMenu.vue'
import { useGitDetailsStore } from '../stores/gitDetails'
import { errorMessage, openInEditor } from '../api/http'
import { repoLabel, useGitStore } from '../stores/git'
import { pendingCount } from '../git/pending'
import { isScratch, useProjectsStore } from '../stores/projects'
import { useNewConversationStore } from '../stores/newConversation'
import { useSessionsStore } from '../stores/sessions'
import { isDiscarded } from '../conversation/marks'
import { shortPath } from '../projectsList'
import { readSplitPercent, writeSplitPercent } from '../projectSplitPref'
import { useMediaQuery } from '../useMediaQuery'

// `session` is the conversation open beside the project (`?sessao=`).
const props = defineProps<{ id: number; session?: string }>()

const projects = useProjectsStore()
const sessions = useSessionsStore()
const gitDetails = useGitDetailsStore()
const repos = computed(() => gitDetails.reposFor(props.id))

const editorError = ref<string | null>(null)
async function openEditor(): Promise<void> {
  if (!project.value) return
  editorError.value = null
  try {
    await openInEditor(project.value.path)
  } catch (e) {
    editorError.value = errorMessage(e)
  }
}
const router = useRouter()
const route = useRoute()
const git = useGitStore()

// Wide screens split the view in two; narrow ones open a conversation on its own page.
const wideScreen = useMediaQuery('(min-width: 1200px)')
const split = computed(() => wideScreen.value && props.session != null)
const splitPercent = ref(readSplitPercent())
watch(
  [() => props.session, wideScreen],
  ([session, wide]) => {
    if (session != null && !wide) void router.replace({ name: 'session', params: { id: session } })
  },
  { immediate: true },
)
function rowTarget(sessionId: string) {
  return wideScreen.value ? { name: 'project', params: { id: props.id }, query: { ...route.query, sessao: sessionId } } : undefined
}

const project = computed(() => projects.byId(props.id))
// The built-in "Sem projeto" shows only its conversations: no path, git or project actions.
const scratch = computed(() => isScratch(project.value))
const TABS = [
  { id: 'conversas', label: 'Conversas' },
  { id: 'git', label: 'Git' },
] as const
type ProjectTab = (typeof TABS)[number]['id']
const activeTab = computed<ProjectTab>(() => scratch.value ? 'conversas' : TABS.find(tab => tab.id === route.query.visao)?.id ?? 'git')
const tabButtons = ref<HTMLButtonElement[]>([])
async function selectTab(tab: ProjectTab): Promise<void> {
  if (activeTab.value === tab) return
  await router.push({ query: { ...route.query, visao: tab } })
}
async function tabKey(event: KeyboardEvent, index: number): Promise<void> {
  const step = event.key === 'ArrowRight' ? 1 : event.key === 'ArrowLeft' ? -1 : 0
  if (!step && event.key !== 'Home' && event.key !== 'End') return
  event.preventDefault()
  const target = event.key === 'Home' ? 0 : event.key === 'End' ? TABS.length - 1 : (index + step + TABS.length) % TABS.length
  await selectTab(TABS[target]!.id)
  await nextTick()
  tabButtons.value[target]?.focus()
}
const summaryRepos = computed(() => git.reposFor(props.id))
// Beside the path: the branch of the folder itself, or how many repositories it holds when it is not one.
const branch = computed(() => {
  const all = summaryRepos.value
  const root = all.find(repo => repo.rel_path === '.') ?? (all.length === 1 ? all[0] : undefined)
  return root ? repoLabel(root) : ''
})
// "N em aberto": this project's conversations that are neither finished nor discarded.
const openConversations = computed(() => sessions.all.filter(session => session.project_id === props.id && session.display_state !== 'finished' && !isDiscarded(session)).length)
// "N com pendências": repositories that ask for attention (see git/pending). No count until git has loaded.
const pendingRepos = computed(() => git.isLoaded(props.id) ? pendingCount(summaryRepos.value) : 0)
const tabCount = computed<Record<Exclude<ProjectTab, 'git'>, string | null>>(() => ({
  conversas: `${openConversations.value} em aberto`,
}))
const gitTabCount = computed(() => pendingRepos.value ? `${pendingRepos.value} com pendências` : null)
watch([() => props.id, project], () => {
  if (project.value && !scratch.value && project.value.available && activeTab.value !== 'git') git.ensure(props.id)
}, { immediate: true })

const sessionsLoading = ref(false)
const sessionsError = ref<string | null>(null)
const actionError = ref<string | null>(null)

const renaming = ref(false)
const renameValue = ref('')
const renameError = ref<string | null>(null)
const savingName = ref(false)
const renameInput = ref<InstanceType<typeof TextField> | null>(null)

const confirmingRemove = ref(false)
const cancelRemoveButton = ref<HTMLButtonElement | null>(null)
const actionsRoot = ref<InstanceType<typeof MoreMenu> | null>(null)
// Opening the confirmation puts focus on the safe choice; closing it gives focus back.
async function askRemove() {
  confirmingRemove.value = true
  renaming.value = false
  await nextTick()
  cancelRemoveButton.value?.focus()
}
function focusActions() {
  const root = actionsRoot.value?.$el as HTMLElement | undefined
  root?.querySelector<HTMLButtonElement>('[data-test="project-actions"]')?.focus()
}
async function cancelRemove() {
  confirmingRemove.value = false
  await nextTick()
  focusActions()
}
const removing = ref(false)

let loadTicket = 0
onBeforeUnmount(() => { loadTicket++ })
async function load(): Promise<void> {
  const ticket = ++loadTicket
  const projectId = props.id
  const current = () => ticket === loadTicket && props.id === projectId
  sessionsError.value = null
  actionError.value = null
  renaming.value = false
  confirmingRemove.value = false
  if (!projects.loaded) {
    try {
      await projects.load()
    } catch {
      return
    }
  }
  if (!current() || !project.value) return
  editorError.value = null
  sessionsLoading.value = true
  try {
    await sessions.loadForProject(projectId)
  } catch (e) {
    if (current()) sessionsError.value = errorMessage(e)
  } finally {
    if (current()) sessionsLoading.value = false
  }
}

watch(() => props.id, load, { immediate: true })

const syncing = ref(false)
async function sync(): Promise<void> {
  if (syncing.value) return
  syncing.value = true
  actionError.value = null
  try {
    await sessions.sync(props.id)
    // Hidden counts live in the project list.
    await projects.load()
  } catch (e) {
    actionError.value = errorMessage(e)
  } finally {
    syncing.value = false
  }
}

const actionItems = computed<MoreMenuItem[]>(() => [
  { id: 'rename', label: 'Renomear' },
  { id: 'remove', label: 'Remover', danger: true },
  { id: 'sync', label: syncing.value ? 'Atualizando…' : 'Atualizar', title: 'Reler o histórico do CLI deste projeto', disabled: syncing.value },
])
function runAction(id: string): void {
  if (id === 'rename') void startRename()
  else if (id === 'remove') void askRemove()
  else if (id === 'sync') void sync()
}

function newSession(): void {
  if (!project.value?.available) return
  useNewConversationStore().open(props.id)
}

async function startRename(): Promise<void> {
  renameValue.value = project.value?.name ?? ''
  renameError.value = null
  confirmingRemove.value = false
  renaming.value = true
  await nextTick()
  renameInput.value?.focus()
  if (document.activeElement instanceof HTMLInputElement) document.activeElement.select()
}

async function closeRename(): Promise<void> {
  renaming.value = false
  await nextTick()
  focusActions()
}

async function saveRename(): Promise<void> {
  if (savingName.value) return
  const name = renameValue.value.trim()
  if (!name) {
    renameError.value = 'O nome não pode ficar vazio.'
    return
  }
  savingName.value = true
  renameError.value = null
  try {
    await renameProject(props.id, name)
    await closeRename()
  } catch (e) {
    renameError.value = errorMessage(e)
  } finally {
    savingName.value = false
  }
}

async function remove(): Promise<void> {
  removing.value = true
  actionError.value = null
  try {
    await projects.remove(props.id)
    await router.push('/inbox')
  } catch (e) {
    actionError.value = errorMessage(e)
    confirmingRemove.value = false
  } finally {
    removing.value = false
  }
}
</script>

<template>
  <div v-if="!project" class="px-4 py-8 sm:px-10">
    <MobileNavigationButton data-test="project-mobile-menu" />
    <p v-if="projects.loaded" class="m-0 text-fg-muted">
      Projeto não encontrado. Ele pode ter sido removido.
      <RouterLink to="/projects" :class="[LINK, 'text-sm']">Ver os projetos</RouterLink>
    </p>
    <p v-else role="status" class="m-0 text-fg-muted">Carregando…</p>
  </div>

  <div v-else :class="split ? 'flex h-full min-w-0' : 'contents'">
    <div
      data-test="project-pane"
      class="flex flex-col gap-5"
      :class="split ? 'min-w-0 shrink-0 overflow-y-auto px-6 py-6 [&>*]:shrink-0' : 'min-w-0 w-full px-4 py-6 lg:px-10 lg:py-8'"
      :style="split ? { width: `${splitPercent}%` } : undefined"
    >
      <!-- The header measures its own pane: beside a conversation it is narrow on a wide screen too. -->
      <div class="@container">
        <header class="flex flex-col gap-4 @2xl:flex-row @2xl:items-start">
          <div class="flex min-w-0 flex-1 items-start gap-3.5">
            <MobileNavigationButton data-test="project-mobile-menu" />
            <ProjectMark v-if="scratch" :project-id="project.id" :size="48" />
            <ProjectLookButton v-else :key="project.id" :project="project" :size="48" />
            <form
              v-if="renaming && !scratch"
              data-test="rename-form"
              class="flex min-w-0 flex-1 flex-col gap-2.5 @2xl:max-w-xl"
              @submit.prevent="saveRename"
              @keydown.esc.prevent="closeRename"
            >
              <TextField ref="renameInput" v-model="renameValue" label="Nome do projeto" :max="100" :error="renameError" test="rename-project" />
              <div class="flex gap-2">
                <button type="submit" :class="BTN" :disabled="savingName">{{ savingName ? 'Salvando…' : 'Salvar' }}</button>
                <button type="button" :class="BTN" @click="closeRename">Cancelar</button>
              </div>
            </form>
            <div v-else class="flex min-w-0 flex-1 flex-wrap items-center gap-x-4 gap-y-1">
              <h1 class="m-0 w-full text-[1.625rem] leading-[1.15] font-semibold tracking-[-0.025em] [font-stretch:88%] [overflow-wrap:anywhere] @2xl:text-[1.875rem]">{{ project.name }}</h1>
              <span v-if="!scratch" data-test="project-path" :title="project.path" class="max-w-full truncate font-mono text-xs text-fg-muted">{{ shortPath(project.path) }}</span>
              <BranchLabel v-if="!scratch && branch" data-test="project-header-branch" :text="branch" muted class="max-w-full" />
            </div>
          </div>

          <div class="flex shrink-0 items-center gap-2">
            <button type="button" data-test="new-session" :class="[BTN_PRIMARY, 'grow @2xl:order-last @2xl:grow-0']" :disabled="!project.available" :aria-describedby="project.available ? undefined : 'new-session-hint'" @click="newSession">
              <IconPlus :size="14" />Nova conversa
            </button>
            <button v-if="!scratch" type="button" data-test="open-editor" :class="BTN" @click="openEditor">Abrir no editor</button>
            <MoreMenu v-if="!scratch" ref="actionsRoot" data-test="project-actions" label="Mais ações do projeto" :items="actionItems" @select="runAction" />
          </div>
        </header>
      </div>

      <p v-if="!project.available && !scratch" id="new-session-hint" class="m-0 flex items-start gap-2 text-sm text-warning-soft">
        <IconAlert :size="15" class="mt-0.5" />
        <span>A pasta deste projeto não existe mais, então nenhuma conversa pode trabalhar nela. Recrie a pasta no mesmo caminho ou remova o projeto.</span>
      </p>

      <p v-if="actionError" role="alert" :class="ERROR">{{ actionError }}</p>
      <p v-if="editorError" role="alert" :class="ERROR">{{ editorError }}</p>

      <section
        v-if="confirmingRemove && !scratch"
        data-test="confirm-remove"
        role="alertdialog"
        aria-labelledby="confirm-remove-title"
        aria-describedby="confirm-remove-text"
        class="flex max-w-2xl flex-col gap-3 rounded-xl border border-diff-del-fg/50 bg-panel p-5"
        @keydown.esc.prevent="cancelRemove"
      >
        <h2 id="confirm-remove-title" class="m-0 text-base font-semibold [overflow-wrap:anywhere]">Remover o projeto {{ project.name }}?</h2>
        <p id="confirm-remove-text" class="m-0 text-sm text-fg-muted">
          A pasta e as conversas não são apagadas. O projeto só deixa de aparecer no Maestro.
          <span class="font-mono text-xs break-all text-fg">{{ project.path }}</span>
          continua como está.
        </p>
        <div class="flex flex-wrap gap-2">
          <button type="button" data-test="confirm-remove-ok" :class="BTN_DANGER" :disabled="removing" @click="remove">{{ removing ? 'Removendo…' : 'Remover projeto' }}</button>
          <button ref="cancelRemoveButton" type="button" data-test="confirm-remove-cancel" :class="BTN" @click="cancelRemove">Cancelar</button>
        </div>
      </section>

      <div v-if="!scratch" role="tablist" aria-label="Áreas do projeto" class="flex min-w-0 gap-1 border-b border-line">
        <button
          v-for="(tab, index) in TABS"
          :id="`project-tab-${tab.id}`"
          :key="tab.id"
          :ref="el => { if (el) tabButtons[index] = el as HTMLButtonElement }"
          type="button"
          role="tab"
          :data-test="`project-tab-${tab.id}`"
          :aria-selected="activeTab === tab.id"
          aria-controls="project-tabpanel"
          :tabindex="activeTab === tab.id ? 0 : -1"
          class="-mb-px flex h-11 min-w-0 cursor-pointer items-center gap-2 border-0 border-b-2 bg-transparent px-3 text-[0.9375rem] whitespace-nowrap first:pl-0.5 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-primary"
          :class="activeTab === tab.id ? 'border-primary font-semibold text-fg' : 'border-transparent font-medium text-fg-muted hover:text-fg'"
          @click="selectTab(tab.id)"
          @keydown="tabKey($event, index)"
        >
          {{ tab.label }}<span v-if="tab.id === 'git' && gitTabCount" data-test="project-tab-git-count" class="truncate text-xs font-normal text-info-soft tabular-nums">{{ gitTabCount }}</span><span v-else-if="tab.id !== 'git' && tabCount[tab.id]" data-test="project-tab-count" class="truncate text-xs font-normal text-fg-muted tabular-nums">{{ tabCount[tab.id] }}</span>
        </button>
      </div>
      <div id="project-tabpanel" :role="scratch ? undefined : 'tabpanel'" :aria-labelledby="scratch ? undefined : `project-tab-${activeTab}`" class="min-w-0">
        <ProjectConversations v-show="activeTab === 'conversas'" :project-id="id" :available="project.available" :row-target="rowTarget" :active-id="split ? session ?? null : null" :loading="sessionsLoading" :load-error="sessionsError" @retry="load" @error="actionError = $event" />
        <section v-if="activeTab === 'git'" data-test="repos" class="flex flex-col gap-3">
          <p v-if="gitDetails.isLoaded(id) && repos.length === 0 && !gitDetails.errorFor(id)" class="m-0 text-sm text-fg-muted">sem repositório git</p>
          <GitPanel :project-id="id" in-address />
          <p v-if="gitDetails.byProject[id]?.limit_reached" data-test="repo-limit" class="m-0 text-xs text-fg-muted">
            Mais de 50 repositórios; só os 50 primeiros são acompanhados.
          </p>
        </section>
      </div>
    </div>
    <template v-if="split && session">
      <SplitDivider v-model="splitPercent" label="Largura da conversa" @change="writeSplitPercent" />
      <section data-test="conversation-pane" aria-label="Conversa" class="min-w-0 flex-1 overflow-hidden">
        <ConversationView :key="session" :id="session" :project-id="id" embedded />
      </section>
    </template>
  </div>
</template>
