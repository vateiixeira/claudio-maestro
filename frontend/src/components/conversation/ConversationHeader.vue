<script setup lang="ts">
import ProjectMark from '../ui/ProjectMark.vue'
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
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
import MobileNavigationButton from '../ui/MobileNavigationButton.vue'
import NextNeedsYou from './NextNeedsYou.vue'
import TitleSuggest from './TitleSuggest.vue'
import { finishWithUndo, markWithUndo } from '../marks/undo'
import { errorMessage, openInEditor } from '../../api/http'
import { behindCount, behindTitle } from '../../gitSync'
import { isDiscarded, markChipText } from '../../conversation/marks'
import { isFailedRound, waitsForYou } from '../../conversation/needsYou'
import { useMinuteClock } from '../../minuteClock'
import { useConversationStore } from '../../stores/conversation'
import { repoLabel, useGitStore } from '../../stores/git'
import { useGroupsStore } from '../../stores/groups'
import { useProjectsStore } from '../../stores/projects'
import { useSessionsStore } from '../../stores/sessions'
import { useTerminalStore } from '../../stores/terminal'
import { displayStateLabel } from '../../sessionState'
import { worktreeLabel } from '../../worktree'
import type { Session } from '../../types/api'

// `detailsOpen`: the Detalhes panel is showing group and branch, so the line below the title keeps only the project.
// `showPath: false` (embedded in the project page): no project link and no "Próxima" button; the page already says where it is.
const props = withDefaults(defineProps<{ id: string; detailsOpen?: boolean; showPath?: boolean }>(), { detailsOpen: false, showPath: true })

const sessions = useSessionsStore()
const ICON = 'flex size-9 shrink-0 items-center justify-center rounded-lg text-fg-muted hover:bg-card hover:text-fg focus-visible:outline-2 focus-visible:outline-primary pointer-coarse:size-11'
const ITEM = 'px-3 py-2 text-left text-sm hover:bg-elevated focus:bg-elevated focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-fg-muted disabled:opacity-40'
// In a narrow column the title needs the room: the actions keep only their drawing (and the name for a screen reader).
const WORD = '@max-4xl:sr-only'
// A project may hold a dozen repositories and worktrees: the line names the first ones and counts the rest.
const REPO_LIMIT = 2
const SEG = 'flex h-9 items-center gap-1.5 rounded-lg px-2.5 text-sm font-medium whitespace-nowrap text-fg-muted hover:bg-card hover:text-fg focus-visible:outline-2 -outline-offset-2 focus-visible:outline-primary'
const conversations = useConversationStore()
const projects = useProjectsStore()
const git = useGitStore()
const groups = useGroupsStore()
const terminal = useTerminalStore()
const now = useMinuteClock()

const listed = computed(() => sessions.find(props.id))
const conv = computed(() => conversations.get(props.id))
const title = computed(() => conv.value?.title ?? listed.value?.title ?? '')
const projectId = computed(() => listed.value?.project_id ?? conv.value?.projectId ?? null)
const project = computed(() => (projectId.value != null ? projects.byId(projectId.value) : undefined))
// Unknown ids (a group this tab has not loaded yet) show nothing.
const group = computed(() => (listed.value?.group_id != null ? groups.byId(listed.value.group_id) : undefined))
const worktree = computed(() => (listed.value ? worktreeLabel(listed.value) : null))
const repos = computed(() => (projectId.value != null ? git.reposFor(projectId.value) : []))
const reposShown = computed(() => repos.value.slice(0, REPO_LIMIT))
const reposHidden = computed(() => repos.value.slice(REPO_LIMIT))
watch(projectId, (id) => { if (id != null) git.ensure(id) }, { immediate: true })
// Announced politely when it changes, for people who cannot see the state icon.
const stateLabel = computed(() => {
  if (!listed.value) return ''
  const state = listed.value.state
  if (state === 'error') return 'Erro'
  if (state === 'awaiting_decision') return 'Espera você'
  return displayStateLabel(listed.value)
})
const showProject = computed(() => props.showPath && !!project.value)
const showDetails = computed(() => !props.detailsOpen && (!!group.value || !!worktree.value || repos.value.length > 0))
const hasMeta = computed(() => showProject.value || showDetails.value || !!listed.value?.label_ids?.length || !!markChip.value)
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

// From the "⋯" menu of a narrow screen: the menu closes and the marks open at the same button.
function markFromMenu() {
  menuOpen.value = false
  const box = menuButton.value?.getBoundingClientRect()
  menuButton.value?.focus()
  markAt.value = { x: box?.left ?? 0, y: (box?.bottom ?? 0) + 4 }
}
const suggest = ref<InstanceType<typeof TitleSuggest> | null>(null)
function suggestFromMenu() {
  menuOpen.value = false
  menuButton.value?.focus()
  suggest.value?.show(menuButton.value)
}
function openTerminal() {
  menuOpen.value = false
  terminal.openPanel(props.id)
}

const error = ref<string | null>(null)
const toggling = ref(false)
// Both can be undone, so neither asks first: the notice offers "Desfazer".
async function run(change: (session: Session) => Promise<void>) {
  if (!listed.value) return
  menuOpen.value = false
  toggling.value = true
  error.value = null
  try {
    await change(listed.value)
  } catch (e) {
    error.value = errorMessage(e)
  } finally {
    toggling.value = false
  }
}
const discardSession = () => run((session) => markWithUndo(session, 'discarded'))
const toggleFinished = () => run((session) => finishWithUndo(session, !isFinished.value))
// Finishing ends the session's terminal and the command in it, so a running one asks first.
const confirmingFinish = ref(false)
function requestToggleFinished() {
  menuOpen.value = false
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
  <header class="@container flex w-full flex-col border-b border-line px-4 py-2 max-sm:px-2">
    <span data-test="state-live" role="status" aria-live="polite" class="sr-only">{{ stateLabel }}</span>
    <div data-test="header-strip" class="flex min-h-10 items-center gap-2">
      <MobileNavigationButton v-if="showPath" />
      <DisplayStateIcon v-if="listed" :display="listed.display_state" :size="18" :quiet="!waitsForYou(listed)" :failed="isFailedRound(listed)" />
      <div data-test="header-title" class="flex min-w-0 grow items-center gap-1">
        <input
          v-if="editing"
          ref="input"
          v-model="draft"
          data-test="title-input"
          aria-label="Título da conversa"
          maxlength="200"
          class="field h-9 min-w-0 grow text-[1.0625rem] font-semibold"
          @keydown.enter.prevent="saveRename"
          @keydown.esc.prevent="editing = false"
        />
        <h1 v-else class="m-0 min-w-0 text-[1.125rem] leading-snug font-semibold [font-stretch:88%] sm:text-xl">
          <button
            type="button"
            data-test="conversation-title"
            title="Clique para renomear"
            class="block min-h-9 max-w-full truncate text-left decoration-fg-subtle underline-offset-4 hover:underline focus-visible:outline-2 focus-visible:outline-primary"
            @click="startRename"
          >{{ title }}</button>
        </h1>
        <!-- Disabled only when the conversation is loaded and empty; before it loads the backend answers. -->
        <TitleSuggest v-if="!editing" ref="suggest" :id="id" :disabled="!!conv && conv.items.length === 0" />
      </div>
      <div data-test="header-actions" class="flex shrink-0 items-center justify-end gap-1">
        <span v-if="copied" role="status" class="shrink-0 text-sm text-ok-soft">ID copiado</span>
        <NextNeedsYou v-if="showPath" :current-id="id" />
        <!-- On a phone these three and the terminal live in the "⋯" menu. -->
        <div v-if="listed" data-test="header-actions-group" role="group" aria-label="Ações da conversa" class="flex shrink-0 items-center max-sm:hidden">
          <button ref="markButton" type="button" data-test="mark-button" title="Marcar" aria-haspopup="menu" :aria-expanded="!!markAt" :class="SEG" @click="toggleMark">
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M7 4h10v16l-5-4-5 4z" /></svg><span :class="WORD">Marcar</span>
          </button>
          <button type="button" data-test="toggle-finished" :title="isFinished ? 'Reabrir' : 'Finalizar'" :class="[SEG, 'disabled:opacity-40']" :disabled="toggling" @click="requestToggleFinished">
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path :d="isFinished ? 'M4 12a8 8 0 1 0 3-6.2M4 4v4h4' : 'M5 12.5 10 17 19 7'" /></svg><span :class="WORD">{{ isFinished ? 'Reabrir' : 'Finalizar' }}</span>
          </button>
          <button v-if="!isDiscarded(listed)" type="button" data-test="header-discard" title="Descartar" :class="[SEG, 'disabled:opacity-40']" :disabled="toggling" @click="discardSession">
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3" /></svg><span :class="WORD">Descartar</span>
          </button>
        </div>
        <button v-if="listed" type="button" data-test="terminal-button" aria-label="Abrir o terminal" title="Abrir o terminal" :class="[ICON, 'max-sm:hidden']" @click="openTerminal"><IconTerminal :size="17" /></button>
        <div ref="menuWrap" class="relative shrink-0">
          <button ref="menuButton" type="button" data-test="header-menu" aria-label="Mais ações" title="Mais ações" aria-haspopup="menu" :aria-expanded="menuOpen" :class="ICON" @click="menuOpen = !menuOpen">
            <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="5" cy="12" r="1" /><circle cx="12" cy="12" r="1" /><circle cx="19" cy="12" r="1" /></svg>
          </button>
          <div v-if="menuOpen" class="menu-scrim" aria-hidden="true" @click="menuOpen = false" />
          <div
            v-if="menuOpen"
            role="menu"
            class="menu-panel absolute right-0 z-[60] mt-1 flex w-60 flex-col rounded-lg border border-line-strong bg-card py-1 shadow-lg max-sm:fixed max-sm:inset-x-0 max-sm:bottom-0 max-sm:mt-0 max-sm:w-auto"
          >
            <template v-if="listed">
              <button type="button" role="menuitem" data-test="menu-rename" :class="[ITEM, 'sm:hidden']" @click="startRename">Renomear</button>
              <button v-if="!editing" type="button" role="menuitem" data-test="menu-suggest" :class="[ITEM, 'sm:hidden disabled:opacity-40']" :disabled="!!conv && conv.items.length === 0" @click="suggestFromMenu">Sugerir título</button>
              <button type="button" role="menuitem" data-test="menu-mark" :class="[ITEM, 'sm:hidden']" @click="markFromMenu">Marcar</button>
              <button type="button" role="menuitem" data-test="menu-finish" :class="[ITEM, 'sm:hidden']" :disabled="toggling" @click="requestToggleFinished">{{ isFinished ? 'Reabrir' : 'Finalizar' }}</button>
              <button v-if="!isDiscarded(listed)" type="button" role="menuitem" data-test="menu-discard" :class="[ITEM, 'sm:hidden']" :disabled="toggling" @click="discardSession">Descartar</button>
              <button type="button" role="menuitem" data-test="menu-terminal" :class="[ITEM, 'sm:hidden']" @click="openTerminal">Abrir o terminal</button>
            </template>
            <button type="button" role="menuitem" data-test="menu-editor" :class="ITEM" :disabled="!project" @click="openProject">Abrir o projeto no editor</button>
            <button type="button" role="menuitem" data-test="menu-copy-id" :class="ITEM" @click="copyId">Copiar o ID da conversa</button>
          </div>
        </div>
        <slot name="details-toggle" />
      </div>
    </div>
    <!-- One line on a phone, scrolled with the finger, so the conversation keeps the screen. -->
    <div
      v-if="hasMeta"
      data-test="header-meta"
      class="flex min-h-7 items-center gap-x-3.5 gap-y-1 text-[0.8125rem] text-fg-muted max-sm:overflow-x-auto max-sm:px-2 max-sm:whitespace-nowrap max-sm:[scrollbar-width:none] sm:flex-wrap"
    >
      <RouterLink
        v-if="showProject && project"
        data-test="header-project"
        :to="{ name: 'project', params: { id: project.id } }"
        class="inline-flex min-h-7 shrink-0 items-center gap-1.5 font-medium text-fg-muted no-underline hover:text-fg"
      ><ProjectMark :project-id="project.id" />{{ project.name }}</RouterLink>
      <button v-if="markChip" ref="markChipButton" type="button" data-test="mark-chip" aria-haspopup="menu" :aria-expanded="!!markAt" class="flex min-h-7 shrink-0 items-center gap-1.5 rounded-md bg-card px-2 text-fg hover:bg-elevated" @click="toggleMark">
        <MarkIcon v-if="listed?.mark" :mark="listed.mark" />{{ markChip }}
      </button>
      <span v-if="listed?.priority" data-test="header-priority" role="img" title="Prioridade" aria-label="Prioridade" class="shrink-0 text-fg-muted"><MarkIcon mark="priority" :size="14" /></span>
      <LabelBadges :ids="listed?.label_ids" />
      <CronBadge v-if="listed" :session="listed" />
      <template v-if="showDetails">
        <span v-if="group" data-test="header-group" class="flex shrink-0 items-center gap-1.5">
          <IconGroup :size="13" class="shrink-0 text-fg-subtle" />{{ group.name }}
        </span>
        <span v-if="worktree" data-test="header-worktree" class="flex min-w-0 items-center" :title="listed?.worktree_path ?? undefined">
          <WorktreeLabel :text="worktree" />
        </span>
        <template v-else>
          <span v-for="repo in reposShown" :key="repo.path" class="flex min-w-0 items-center">
            <BranchLabel :text="repoLabel(repo)" :muted="!!repo.error" />
            <span
              v-if="behindCount(repo) > 0"
              data-test="header-behind"
              :title="behindTitle(repo, now)"
              class="ml-1.5 inline-flex shrink-0 items-center gap-1 text-[0.8125rem] tabular-nums text-info-soft"
            ><IconArrowDown :size="12" />{{ behindCount(repo) }} para baixar</span>
          </span>
          <span v-if="reposHidden.length" data-test="header-more-repos" class="shrink-0" :title="reposHidden.map(repoLabel).join('\n')">mais {{ reposHidden.length }}</span>
        </template>
      </template>
    </div>
    <p v-if="error" data-test="header-error" role="alert" class="m-0 py-1 text-sm text-diff-del-fg max-sm:px-2">{{ error }}</p>
    <p
      v-if="conv?.externalActivity"
      data-test="external-activity"
      role="status"
      class="-mx-4 mt-2 mb-0 border-t border-line px-4 pt-2 text-[0.8125rem] text-warning-soft max-sm:-mx-2"
    >Esta conversa mudou fora do app no último minuto. Usar o terminal e o app ao mesmo tempo pode embaralhar o histórico.</p>
    <ConfirmDialog
      v-if="confirmingFinish"
      title="Finalizar com o terminal rodando?"
      confirm-label="Finalizar"
      tone="warn"
      @cancel="confirmingFinish = false"
      @confirm="confirmFinish"
    >
      <p class="m-0 text-sm text-fg-muted">Há um comando rodando no terminal desta conversa. Finalizar encerra o terminal e o comando.</p>
    </ConfirmDialog>
    <MarkPopover v-if="markAt && listed" :session="listed" :x="markAt.x" :y="markAt.y" :ignore="[markButton, markChipButton]" @close="markAt = null" />
  </header>
</template>
