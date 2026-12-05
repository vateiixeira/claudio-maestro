<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, toRef, watch } from 'vue'
import { RouterLink } from 'vue-router'
import BranchLabel from '../git/BranchLabel.vue'
import WorktreeLabel from '../git/WorktreeLabel.vue'
import CronBadge from '../CronBadge.vue'
import DisplayStateIcon from '../DisplayStateIcon.vue'
import MarkIcon from '../MarkIcon.vue'
import MarkPopover from '../marks/MarkPopover.vue'
import IconArrowDown from '../icons/IconArrowDown.vue'
import IconGroup from '../icons/IconGroup.vue'
import IconTerminal from '../icons/IconTerminal.vue'
import ConfirmDialog from '../ConfirmDialog.vue'
import LabelBadges from '../labels/LabelBadges.vue'
import NextNeedsYou from './NextNeedsYou.vue'
import TitleSuggest from './TitleSuggest.vue'
import { useRunTask } from './useRunTask'
import { errorMessage, openInEditor } from '../../api/http'
import { behindCount, behindTitle } from '../../gitSync'
import { isDiscarded, markChipText } from '../../conversation/marks'
import { needsYou } from '../../conversation/needsYou'
import { useMinuteClock } from '../../minuteClock'
import { useConversationStore } from '../../stores/conversation'
import { repoLabel, useGitStore } from '../../stores/git'
import { useGroupsStore } from '../../stores/groups'
import { useProjectsStore } from '../../stores/projects'
import { useOrgStore } from '../../stores/org'
import { useSessionsStore } from '../../stores/sessions'
import { useTerminalStore } from '../../stores/terminal'
import { displayStateLabel } from '../../sessionState'
import { worktreeLabel } from '../../worktree'

// `detailsOpen`: the Detalhes panel is showing project, group and branch, so the line below the strip stays out.
// `showPath: false` (embedded in the project page): no "Conversas > project" path and no "Próxima" button.
const props = withDefaults(defineProps<{ id: string; detailsOpen?: boolean; showPath?: boolean }>(), { detailsOpen: false, showPath: true })

const sessions = useSessionsStore()
const org = useOrgStore()
const SEG = 'flex items-center gap-1.5 px-[11px] text-[0.78125rem] whitespace-nowrap text-fg-muted hover:bg-card hover:text-fg focus-visible:outline-2 -outline-offset-2 focus-visible:outline-primary'
const BADGE = 'max-w-56 shrink-0 truncate rounded-full border border-line-strong px-1.5 font-mono text-[0.6875rem] text-fg-muted'
const conversations = useConversationStore()
const projects = useProjectsStore()
const git = useGitStore()
const groups = useGroupsStore()
const terminal = useTerminalStore()
const now = useMinuteClock()

const listed = computed(() => sessions.find(props.id))
// The agent whose main conversation this is: the header links to its settings.
const mainOf = computed(() => org.isMainSession(props.id))
// A run of an agent (not its main conversation): the agent and, when the run belongs to a task, the task.
const { agentId, agent, taskId } = useRunTask(toRef(props, 'id'))
const agentName = computed(() => agent.value?.name)
const conv = computed(() => conversations.get(props.id))
const title = computed(() => conv.value?.title ?? listed.value?.title ?? '')
const projectId = computed(() => listed.value?.project_id ?? conv.value?.projectId ?? null)
const project = computed(() => (projectId.value != null ? projects.byId(projectId.value) : undefined))
// Unknown ids (a group this tab has not loaded yet) show nothing.
const group = computed(() => (listed.value?.group_id != null ? groups.byId(listed.value.group_id) : undefined))
const worktree = computed(() => (listed.value ? worktreeLabel(listed.value) : null))
const repos = computed(() => (projectId.value != null ? git.reposFor(projectId.value) : []))
watch(projectId, (id) => { if (id != null) git.ensure(id) }, { immediate: true })
// Announced politely when it changes, for people who cannot see the state icon.
const stateLabel = computed(() => {
  if (!listed.value) return ''
  const state = listed.value.state
  if (state === 'error') return 'Erro'
  if (state === 'awaiting_decision') return 'Aguardando você'
  return displayStateLabel(listed.value)
})
// Branch, worktree and group; the project joins them in the line below the strip when the breadcrumb does not show it.
const hasDetails = computed(() => !!group.value || !!worktree.value || repos.value.length > 0)
const hasMeta = computed(() => !!project.value || hasDetails.value)
const isFinished = computed(() => listed.value?.display_state === 'finished')

const markAt = ref<{ x: number; y: number } | null>(null)
const markButton = ref<HTMLButtonElement | null>(null)
const markChipButton = ref<HTMLButtonElement | null>(null)
const markChip = computed(() => (listed.value ? markChipText(listed.value, new Date()) : null))
// The button and the chip both toggle. The popover leaves their pointerdown alone, so the click closes it instead of reopening.
function toggleMark(event: MouseEvent) {
  if (markAt.value) {
    markAt.value = null
    return
  }
  const trigger = event.currentTarget as HTMLElement
  trigger.focus() // Safari does not focus buttons on click; the popover gives the focus back to this element
  const box = trigger.getBoundingClientRect()
  markAt.value = { x: box.left, y: box.bottom + 4 }
}

const error = ref<string | null>(null)
const toggling = ref(false)
async function discardSession() {
  toggling.value = true
  error.value = null
  try {
    await sessions.setMark(props.id, 'discarded')
  } catch (e) {
    error.value = errorMessage(e)
  } finally {
    toggling.value = false
  }
}
// Finishing ends the session's terminal and the command in it, so a running one asks first.
const confirmingFinish = ref(false)
function requestToggleFinished() {
  if (!isFinished.value && terminal.sessions[props.id]?.busy) {
    confirmingFinish.value = true
    return
  }
  void toggleFinished()
}
function confirmFinish() {
  confirmingFinish.value = false
  void toggleFinished()
}
async function toggleFinished() {
  toggling.value = true
  error.value = null
  try {
    await sessions.setFinished(props.id, !isFinished.value)
  } catch (e) {
    error.value = errorMessage(e)
  } finally {
    toggling.value = false
  }
}

// Inline rename: Enter saves, Esc cancels.
const editing = ref(false)
const draft = ref('')
const input = ref<HTMLInputElement | null>(null)
async function startRename() {
  menuOpen.value = false
  draft.value = title.value
  error.value = null
  editing.value = true
  await nextTick()
  input.value?.select()
}
async function saveRename() {
  const value = draft.value.trim()
  if (!value) {
    error.value = 'O título não pode ficar vazio.'
    return
  }
  try {
    await sessions.rename(props.id, value)
    if (conv.value) conv.value.title = value
    editing.value = false
    error.value = null
  } catch (e) {
    error.value = errorMessage(e)
  }
}

const menuOpen = ref(false)
const menuWrap = ref<HTMLElement | null>(null)
const menuButton = ref<HTMLButtonElement | null>(null)
function onDocumentKeydown(event: KeyboardEvent) {
  // An Esc already handled by a layer above (a dialog, say) is not ours; ours is consumed so the drawer stays.
  if (event.key !== 'Escape' || event.defaultPrevented) return
  event.preventDefault()
  menuOpen.value = false
  menuButton.value?.focus()
}
function onDocumentPointerdown(event: Event) {
  if (menuWrap.value && event.target instanceof Node && menuWrap.value.contains(event.target)) return
  menuOpen.value = false
}
function removeMenuListeners() {
  document.removeEventListener('keydown', onDocumentKeydown)
  document.removeEventListener('pointerdown', onDocumentPointerdown)
}
// While the menu is open, Esc anywhere and a click outside close it.
watch(menuOpen, (open) => {
  removeMenuListeners()
  if (!open) return
  document.addEventListener('keydown', onDocumentKeydown)
  document.addEventListener('pointerdown', onDocumentPointerdown)
})
onBeforeUnmount(removeMenuListeners)
const copied = ref(false)
let copiedTimer: ReturnType<typeof setTimeout> | null = null
onBeforeUnmount(() => { if (copiedTimer) clearTimeout(copiedTimer) })
async function copyId() {
  menuOpen.value = false
  try {
    await navigator.clipboard.writeText(props.id)
    copied.value = true
    copiedTimer = setTimeout(() => { copied.value = false }, 2000)
  } catch {
    error.value = 'Não foi possível copiar o ID.'
  }
}
async function openProject() {
  menuOpen.value = false
  if (!project.value) return
  try {
    await openInEditor(project.value.path)
  } catch (e) {
    error.value = errorMessage(e)
  }
}
</script>

<template>
  <header class="flex w-full flex-col border-b border-line">
    <span data-test="state-live" role="status" aria-live="polite" class="sr-only">{{ stateLabel }}</span>
    <div data-test="header-strip" class="flex min-h-14 flex-wrap items-center gap-3 px-4 py-2">
      <DisplayStateIcon v-if="listed" :display="listed.display_state" :size="16" :quiet="!needsYou(listed)" />
      <!-- O título e as ações passam para linhas próprias quando falta espaço. -->
      <div data-test="header-title" class="flex min-w-0 grow basis-64 items-center gap-3">
        <nav v-if="showPath" data-test="breadcrumb" aria-label="Trilha" class="flex min-w-0 shrink items-center gap-1 text-xs text-fg-muted max-sm:hidden">
          <RouterLink to="/sessions" class="inline-flex min-h-8 shrink-0 items-center no-underline text-fg-muted hover:text-fg">Conversas</RouterLink>
          <template v-if="project">
            <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="shrink-0" aria-hidden="true"><polyline points="9 6 15 12 9 18" /></svg>
            <RouterLink :to="{ name: 'project', params: { id: project.id } }" class="inline-flex min-h-8 min-w-0 items-center gap-1.5 no-underline text-fg-muted hover:text-fg">
              <span class="size-2 shrink-0 rounded-[3px]" :style="{ backgroundColor: project.color }" /><span class="truncate">{{ project.name }}</span>
            </RouterLink>
          </template>
          <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="shrink-0" aria-hidden="true"><polyline points="9 6 15 12 9 18" /></svg>
        </nav>
        <!-- Before the title (shrink-0, so it never pushes the title out). Disabled only when the conversation is loaded and empty; before it loads the backend answers. -->
        <TitleSuggest v-if="!editing" :id="id" :disabled="!!conv && conv.items.length === 0" />
        <input
          v-if="editing"
          ref="input"
          v-model="draft"
          data-test="title-input"
          aria-label="Título da conversa"
          maxlength="200"
          class="h-9 min-w-0 grow rounded-md border border-line-strong bg-elevated px-2.5 text-[1.0625rem] font-semibold text-fg outline-none focus:border-fg-muted"
          @keydown.enter.prevent="saveRename"
          @keydown.esc.prevent="editing = false"
        />
        <h1 v-else class="m-0 min-w-0 grow text-[1.0625rem] leading-snug font-semibold tracking-tight">
          <button
            type="button"
            data-test="conversation-title"
            title="Clique para renomear"
            class="block min-h-8 max-w-full truncate text-left decoration-fg-subtle underline-offset-4 hover:underline focus-visible:outline-2 focus-visible:outline-primary"
            @click="startRename"
          >{{ title }}</button>
        </h1>
        <span v-if="mainOf" data-test="main-badge" :title="`Conversa principal de ${mainOf.name}`" :class="BADGE">Conversa principal de {{ mainOf.name }}</span>
        <span v-else-if="agentId != null" data-test="agent-badge" :title="agentName ? `Agente · ${agentName}` : 'Agente'" :class="BADGE">{{ agentName ? `Agente · ${agentName}` : 'Agente' }}</span>
        <RouterLink v-if="taskId != null" :to="`/tarefas/${taskId}`" data-test="task-badge" :class="[BADGE, 'text-info-soft no-underline hover:bg-card focus-visible:outline-2 focus-visible:outline-primary']">Tarefa #{{ taskId }}</RouterLink>
        <LabelBadges :ids="listed?.label_ids" class="[&>[data-test=label-badge]]:min-w-0 [&>[data-test=label-badge]]:shrink" />
        <CronBadge v-if="listed" :session="listed" />
      </div>
      <!-- Quebram linha numa coluna estreita: shrink-0 em fila única vazava e fazia a página rolar. -->
      <div data-test="header-actions" class="flex min-w-0 flex-wrap items-center justify-end gap-3">
        <button v-if="markChip" ref="markChipButton" type="button" data-test="mark-chip" aria-haspopup="menu" :aria-expanded="!!markAt" class="flex h-7 shrink-0 items-center gap-1.5 rounded-md border border-line px-2 text-xs text-fg-muted hover:bg-card" @click="toggleMark">
          <MarkIcon v-if="listed?.mark" :mark="listed.mark" />{{ markChip }}
        </button>
        <span v-if="listed?.priority" data-test="header-priority" role="img" title="Prioridade" aria-label="Prioridade" class="shrink-0 text-fg-muted"><MarkIcon mark="priority" :size="13" /></span>
        <span v-if="copied" role="status" class="shrink-0 text-xs text-primary-soft">ID copiado</span>
        <RouterLink v-if="mainOf" :to="{ name: 'agents', params: { projectId: mainOf.project_id }, query: { agente: String(mainOf.id), aba: 'definicao' } }" data-test="configure-agent" class="flex h-[30px] shrink-0 items-center gap-1.5 rounded-lg border border-line-strong px-[11px] text-[0.78125rem] text-fg-muted no-underline hover:bg-card hover:text-fg focus-visible:outline-2 focus-visible:outline-primary">
          <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="3" /><path d="M12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9 7 7M17 17l2.1 2.1M4.9 19.1 7 17M17 7l2.1-2.1" /></svg>Configurar agente
        </RouterLink>
        <NextNeedsYou v-if="showPath" :current-id="id" />
        <div
          v-if="listed"
          data-test="header-actions-group"
          role="group"
          aria-label="Ações da conversa"
          class="inline-flex h-[30px] shrink-0 overflow-hidden rounded-lg border border-line-strong [&>button+button]:border-l [&>button+button]:border-line"
        >
          <button ref="markButton" type="button" data-test="mark-button" aria-haspopup="menu" :aria-expanded="!!markAt" :class="SEG" @click="toggleMark">
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M7 4h10v16l-5-4-5 4z" /></svg>Marcar
          </button>
          <button
            type="button"
            data-test="toggle-finished"
            :class="[SEG, 'disabled:opacity-40', isFinished ? 'text-primary-soft' : 'text-fg-muted']"
            :disabled="toggling"
            @click="requestToggleFinished"
          >
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 12.5 10 17 19 7" /></svg>{{ isFinished ? 'Reabrir' : 'Finalizar' }}
          </button>
          <button
            v-if="!isDiscarded(listed)"
            type="button"
            data-test="header-discard"
            :class="[SEG, 'disabled:opacity-40']"
            :disabled="toggling"
            @click="discardSession"
          >
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3" /></svg>Descartar
          </button>
        </div>
        <div ref="menuWrap" class="relative shrink-0">
          <button
            ref="menuButton"
            type="button"
            data-test="header-menu"
            aria-label="Mais ações"
            title="Mais ações"
            aria-haspopup="menu"
            :aria-expanded="menuOpen"
            class="flex size-[30px] items-center justify-center rounded-lg text-fg-muted hover:bg-card hover:text-fg focus-visible:outline-2 focus-visible:outline-primary"
            @click="menuOpen = !menuOpen"
          >
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="5" cy="12" r="1" /><circle cx="12" cy="12" r="1" /><circle cx="19" cy="12" r="1" /></svg>
          </button>
          <div
            v-if="menuOpen"
            role="menu"
            class="absolute right-0 z-20 mt-1 flex w-56 flex-col rounded-lg border border-line-strong bg-card py-1 shadow-lg"
          >
            <button type="button" role="menuitem" data-test="menu-editor" class="px-3 py-2 text-left text-sm hover:bg-elevated focus:bg-elevated focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-fg-muted" :disabled="!project" @click="openProject">Abrir projeto no editor</button>
            <button type="button" role="menuitem" data-test="menu-copy-id" class="px-3 py-2 text-left text-sm hover:bg-elevated focus:bg-elevated focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-fg-muted" @click="copyId">Copiar ID da sessão</button>
          </div>
        </div>
        <button
          v-if="listed"
          type="button"
          data-test="terminal-button"
          aria-label="Abrir o terminal"
          title="Abrir o terminal"
          class="flex size-[30px] shrink-0 items-center justify-center rounded-lg text-fg-muted hover:bg-card hover:text-fg focus-visible:outline-2 focus-visible:outline-primary"
          @click="terminal.openPanel(id)"
        ><IconTerminal :size="16" /></button>
        <slot name="details-toggle" />
      </div>
    </div>
    <div
      v-if="!detailsOpen && hasMeta"
      data-test="header-meta"
      class="flex flex-wrap items-center gap-x-3 gap-y-1 px-4 pb-2 text-xs text-fg-muted"
      :class="{ 'sm:hidden': showPath && !hasDetails }"
    >
      <!-- With the breadcrumb (from 640px up) the project is already in the strip; below that the breadcrumb is hidden. -->
      <span v-if="project" data-test="header-project" class="flex items-center gap-1.5" :class="{ 'sm:hidden': showPath }">
        <span class="size-2 rounded-[3px]" :style="{ backgroundColor: project.color }" />{{ project.name }}
      </span>
      <span v-if="group" data-test="header-group" class="flex items-center gap-1.5">
        <IconGroup :size="12" class="shrink-0 text-fg-subtle" />{{ group.name }}
      </span>
      <span v-if="worktree" data-test="header-worktree" class="flex items-center" :title="listed?.worktree_path ?? undefined">
        <WorktreeLabel :text="worktree" />
      </span>
      <template v-else>
        <span v-for="repo in repos" :key="repo.path" class="flex items-center">
          <BranchLabel :text="repoLabel(repo)" :muted="!!repo.error" />
          <span
            v-if="behindCount(repo) > 0"
            data-test="header-behind"
            :title="behindTitle(repo, now)"
            class="ml-1.5 inline-flex shrink-0 items-center gap-1 rounded-full border border-line-strong py-px pr-2 pl-1.5 font-mono text-xs tabular-nums text-secondary-soft"
          ><IconArrowDown :size="11" />{{ behindCount(repo) }} para baixar</span>
        </span>
      </template>
    </div>
    <p v-if="error" data-test="header-error" role="alert" class="m-0 px-4 pb-2 text-sm text-diff-del-fg">{{ error }}</p>
    <p
      v-if="conv?.externalActivity"
      data-test="external-activity"
      role="status"
      class="m-0 border-t border-secondary/40 bg-secondary-tint px-4 py-2 text-xs text-secondary-soft"
    >Esta sessão foi modificada fora do app no último minuto. Usar a mesma sessão no CLI e aqui ao mesmo tempo pode embaralhar o histórico.</p>
    <ConfirmDialog
      v-if="confirmingFinish"
      title="Finalizar com o terminal rodando?"
      confirm-label="Finalizar"
      tone="warn"
      @cancel="confirmingFinish = false"
      @confirm="confirmFinish"
    >
      <p class="m-0 text-sm text-fg-muted">Há um comando rodando no terminal desta sessão. Finalizar encerra o terminal e o comando.</p>
    </ConfirmDialog>
    <MarkPopover v-if="markAt && listed" :session="listed" :x="markAt.x" :y="markAt.y" :ignore="[markButton, markChipButton]" @close="markAt = null" />
  </header>
</template>
