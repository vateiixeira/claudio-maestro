<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, useId, watch } from 'vue'
import { useRouter } from 'vue-router'
import ScmFileGroup from './ScmFileGroup.vue'
import ScmPrimaryButton from './ScmPrimaryButton.vue'
import ScmConfirm from './ScmConfirm.vue'
import BranchMenu from './BranchMenu.vue'
import CreateBranchDialog from './CreateBranchDialog.vue'
import MergeBanner from './MergeBanner.vue'
import ScmRepoMenu from './ScmRepoMenu.vue'
import RepoName from '../RepoName.vue'
import { GIT_ICON, GIT_MORE } from '../gitStyles'
import RepoStateBadges from '../RepoStateBadges.vue'
import IconAlert from '../../icons/IconAlert.vue'
import IconCheck from '../../icons/IconCheck.vue'
import IconChevron from '../../icons/IconChevron.vue'
import IconClose from '../../icons/IconClose.vue'
import { compareBranch, errorMessage, getRepoLog, openInEditor, sendMessage } from '../../../api/http'
import { busyLabel } from '../../../git/busyLabel'
import { conflictPrompt } from '../../../git/conflictPrompt'
import { clearDraft, readDraft, readMergeMessage, writeDraft, writeMergeMessage } from '../../../git/commitDraft'
import { runningLine, type Confirmation } from '../../../git/confirmation'
import { primaryAction, type PrimaryKind } from '../../../git/primaryAction'
import { REPO_ROW_GRID } from '../../../git/repoRowGrid'
import { useRepoExpansion } from '../../../git/repoExpansion'
import { repoLabel, syncCounts } from '../../../git/repoLabel'
import { runningSessionIn } from '../../../git/runningSession'
import { useGitDetailsStore } from '../../../stores/gitDetails'
import { useGitOpsStore } from '../../../stores/gitOps'
import { useProjectsStore } from '../../../stores/projects'
import { useSessionsStore } from '../../../stores/sessions'
import { isMacPlatform } from '../../../platform'
import { useMediaQuery } from '../../../useMediaQuery'
import type { BranchRef, GitOpAnswer, GitOpKind, LogCommit, RepoDetails, RepoFile } from '../../../types/api'

const props = withDefaults(defineProps<{
  projectId: number
  repo: RepoDetails
  collapseAll: number
  startOpen: boolean
  /** A repository with nothing to do: a lower row with a muted name. */
  quiet?: boolean
}>(), { quiet: false })

const emit = defineEmits<{ history: [] }>()
const details = useGitDetailsStore()
const ops = useGitOpsStore()
const projects = useProjectsStore()
const sessions = useSessionsStore()

const open = useRepoExpansion(() => props.projectId, () => props.repo.path, 'scm', () => props.startOpen)
watch(() => props.collapseAll, () => { open.value = false })

const name = computed(() => repoLabel(props.repo, projects.byId(props.projectId)?.name))
const state = computed(() => props.repo.state ?? null)
const readOnly = computed(() => state.value?.read_only ?? null)
const sync = computed(() => syncCounts(props.repo))
const running = computed(() => runningSessionIn(sessions.all, props.repo.path))
const busyKind = computed(() => ops.busyFor(props.repo.path))
// Between choosing the branch and the dialog, while the commits that would come in are counted.
const preparingMerge = ref(false)
const busy = computed(() => (busyKind.value ? busyLabel(busyKind.value, props.repo) : preparingMerge.value ? 'Mesclando…' : null))
const error = computed(() => ops.errorFor(props.repo.path))
const showOutput = ref(false)
watch(error, () => { showOutput.value = false })
const revision = computed(() => details.revisionFor(props.projectId, props.repo.path))
const branchName = computed(() => (props.repo.detached ? (props.repo.head ?? '') : (props.repo.branch ?? '')))
const dirty = computed(() => props.repo.files.length > 0)

const message = ref(readDraft(props.repo.path))
watch(message, (text) => writeDraft(props.repo.path, text))
const action = computed(() => primaryAction(props.repo, message.value))
const mac = isMacPlatform()
const hintId = useId()
const messageId = useId()
/** What the server takes (`MAX_MESSAGE` in gitops.py); the counter only shows near it. */
const MESSAGE_MAX = 10_000
const nearLimit = computed(() => message.value.length >= MESSAGE_MAX * 0.9)
const modifierName = mac ? 'Cmd' : 'Ctrl'
// The hint belongs to the message field: without it (a clean repository) there is nothing to commit by keyboard.
const showHint = computed(() => (dirty.value || merging.value) && (action.value.kind === 'commit' || action.value.kind === 'merge-continue'))

const staged = computed(() => props.repo.files.filter((f) => f.status === 'staged'))
// Files in conflict never go through the plain stage and discard: `git add` would mark them as
// resolved even with the markers still in.
const conflictFiles = computed(() => props.repo.files.filter((f) => f.status === 'conflict'))
const changes = computed(() => props.repo.files.filter((f) => f.status !== 'staged' && f.status !== 'conflict'))
const merging = computed(() => state.value?.merging === true)
const conflictLabels = computed(() => ({ ours: branchName.value, theirs: state.value?.merge_branch ?? '' }))
const changedPaths = computed(() => new Set(props.repo.files.map((f) => f.path)).size)

// The merge message git prepared fills the field when a merge starts, and leaves with it. What
// the app put there is kept apart from the draft, so that it can be told from what the person
// typed even after the component was mounted again.
watch(merging, (now) => {
  if (now) {
    if (message.value.trim()) return
    const text = state.value?.merge_message ?? `Merge branch '${state.value?.merge_branch ?? ''}'`
    writeMergeMessage(props.repo.path, text)
    message.value = text
    return
  }
  const known = readMergeMessage(props.repo.path)
  if (known === null) return
  if (message.value === known) message.value = ''
  writeMergeMessage(props.repo.path, null)
}, { immediate: true })

// Confirmation dialog: `ask` resolves with the answer.
const pending = ref<{ value: Confirmation; resolve: (ok: boolean) => void } | null>(null)
function ask(value: Confirmation): Promise<boolean> {
  return new Promise((resolve) => { pending.value = { value, resolve } })
}
function answer(ok: boolean): void {
  pending.value?.resolve(ok)
  pending.value = null
}
// Leaving the screen with the dialog open: whoever awaits `ask` must not wait forever.
onBeforeUnmount(() => answer(false))

function act(kind: GitOpKind, body: Record<string, unknown> = {}): Promise<GitOpAnswer | null> {
  return ops.run(props.projectId, props.repo.path, kind, body)
}

async function commit(): Promise<void> {
  if (action.value.kind !== 'commit' || action.value.disabled || busyKind.value) return
  const sent = message.value
  const done = await act('commit', { message: sent })
  // Typing went on while the commit ran: what is in the field now was not committed.
  if (done && message.value === sent) {
    message.value = ''
    clearDraft(props.repo.path)
    writeMergeMessage(props.repo.path, null)
  }
}

async function discard(files: RepoFile[]): Promise<void> {
  const paths = [...new Set(files.map((f) => f.path))]
  const one = paths.length === 1 ? files[0] : null
  const lines = one
    ? ['O arquivo volta ao último commit. Não dá para desfazer pelo app.']
    : ['Os arquivos voltam ao último commit. Não dá para desfazer pelo app.']
  if (merging.value) lines.push(one ? 'Também desfaz o que o merge trouxe para este arquivo.' : 'Também desfaz o que o merge trouxe para estes arquivos.')
  if (files.some((f) => f.status === 'untracked')) lines.push('Num arquivo novo, ainda fora do git, descartar apaga o arquivo.')
  if (running.value) lines.unshift(runningLine('discard'))
  const ok = await ask({
    title: one ? 'Descartar alterações?' : `Descartar ${paths.length} alterações?`,
    confirmLabel: running.value ? 'Descartar mesmo assim' : 'Descartar',
    tone: 'danger',
    running: running.value,
    repoName: name.value,
    lines,
    file: one ? { path: one.path, kind: one.kind ?? 'M', added: one.added, removed: one.removed, untracked: one.status === 'untracked' } : undefined,
  })
  if (ok) await act('discard', { paths })
}

const router = useRouter()
const wideScreen = useMediaQuery('(min-width: 1200px)')
const chip = ref<HTMLButtonElement | null>(null)
const menu = ref<'switch' | 'merge' | null>(null)
const creating = ref<{ initial: string; error: string | null } | null>(null)

/** Back to the branch button after a menu or dialog closes without acting. */
function focusChip(): void {
  void nextTick(() => chip.value?.focus())
}
function closeMenu(restoreFocus = true): void {
  menu.value = null
  if (restoreFocus) focusChip()
}
function closeCreating(): void {
  creating.value = null
  focusChip()
}

async function switchTo(branch: BranchRef): Promise<void> {
  menu.value = null
  const target = branch.ref.startsWith('refs/remotes/') ? branch.name.slice(branch.name.indexOf('/') + 1) : branch.name
  if (running.value) {
    const ok = await ask({
      title: `Trocar para ${target}?`, confirmLabel: 'Trocar mesmo assim', tone: 'warn',
      running: running.value, repoName: name.value, lines: [runningLine('switch')],
    })
    if (!ok) return focusChip()
  }
  await act('switch', { ref: branch.ref })
}

async function mergeIn(branch: BranchRef): Promise<void> {
  menu.value = null
  if (preparingMerge.value || busyKind.value) return
  let incoming: number | null = null
  preparingMerge.value = true
  try {
    incoming = (await compareBranch(props.projectId, props.repo.path, branch.ref)).incoming
  } catch {
    incoming = null
  } finally {
    preparingMerge.value = false
  }
  const count = incoming == null ? `Entram os commits de ${branch.name}.`
    : incoming === 0 ? `Não entra nenhum commit de ${branch.name}: ${branchName.value} já tem tudo.`
    : incoming === 1 ? `Entra 1 commit de ${branch.name}.` : `Entram ${incoming} commits de ${branch.name}.`
  const lines = [
    `${count} Se as duas branches mexeram nas mesmas linhas, o merge para em conflito e o bloco mostra o que resolver.`,
    `${branchName.value} continua sendo a branch atual.`,
    'Nada é enviado ao remoto.',
  ]
  if (running.value) lines.unshift(runningLine('merge'))
  const ok = await ask({
    title: `Mesclar ${branch.name} em ${branchName.value}?`,
    confirmLabel: running.value ? 'Mesclar mesmo assim' : 'Mesclar',
    tone: running.value ? 'warn' : 'primary',
    running: running.value, repoName: name.value, lines,
  })
  if (!ok) return focusChip()
  const done = await act('merge', { ref: branch.ref })
  if (done) open.value = true
}

async function createBranch(newName: string): Promise<void> {
  if (!creating.value) return
  creating.value.error = null
  const done = await act('branch', { name: newName })
  if (done) {
    creating.value = null
    return
  }
  // The error belongs to the dialog, not to the repository's line.
  if (creating.value) creating.value.error = ops.errorFor(props.repo.path)?.message ?? null
  ops.dismiss(props.repo.path)
}

async function abortMerge(): Promise<void> {
  const ok = await ask({
    title: 'Abortar o merge?', confirmLabel: 'Abortar merge', tone: 'danger', running: running.value, repoName: name.value,
    lines: ['Os arquivos voltam a como estavam antes do merge. O que você já resolveu se perde.', 'Não dá para desfazer pelo app.'],
  })
  if (ok && await act('merge-abort')) {
    message.value = ''
    clearDraft(props.repo.path)
    writeMergeMessage(props.repo.path, null)
  }
}

async function finishMerge(): Promise<void> {
  if (action.value.kind !== 'merge-continue' || action.value.disabled || busyKind.value) return
  if (await act('merge-continue', { message: message.value })) {
    message.value = ''
    clearDraft(props.repo.path)
    writeMergeMessage(props.repo.path, null)
  }
}

/** How many of the commits the Enviar takes along are listed; the rest is in the history. */
const OUTGOING_SHOWN = 10
// Whether this repository has commits to send that the list should show: the body is open, a
// branch with an upstream, and not read-only.
const outgoingWanted = computed(() => open.value && !props.repo.error && !readOnly.value && !props.repo.detached && props.repo.upstream != null && (props.repo.ahead ?? 0) > 0)
const headSha = computed(() => props.repo.head_sha ?? props.repo.head ?? null)

// The details endpoint sends no commits, so the list is read here from the history API, apart from
// the shared history store: that one belongs to the Commits tab (its chosen branch, its snapshot,
// the pages the person loaded). Without `ref` and snapshot the backend lists what HEAD has ahead.
const outgoingList = ref<{ commits: LogCommit[]; error: string | null; loading: boolean }>({ commits: [], error: null, loading: false })
let outgoingAbort: AbortController | null = null
let outgoingRun = 0
function stopOutgoing(): void {
  outgoingAbort?.abort()
  outgoingAbort = null
  outgoingRun++
}
function loadOutgoing(): void {
  stopOutgoing()
  const controller = new AbortController()
  outgoingAbort = controller
  const run = outgoingRun
  outgoingList.value = { commits: [], error: null, loading: true }
  getRepoLog(props.projectId, props.repo.path, null, 0, OUTGOING_SHOWN, controller.signal, { direction: 'outgoing' }).then(
    (page) => {
      // An answer that left before a newer request is older than it, whatever the order it arrives in.
      if (run !== outgoingRun) return
      outgoingList.value = { commits: page.commits.slice(0, OUTGOING_SHOWN), error: null, loading: false }
    },
    (e) => {
      if (run !== outgoingRun) return
      outgoingList.value = { commits: [], error: errorMessage(e), loading: false }
    },
  )
}
// Read again when HEAD or the count changes (a commit, push or pull happened); not at all closed.
watch([outgoingWanted, headSha, () => props.repo.ahead ?? 0], ([wanted]) => {
  if (!wanted) {
    stopOutgoing()
    outgoingList.value = { commits: [], error: null, loading: false }
    return
  }
  loadOutgoing()
}, { immediate: true })
onBeforeUnmount(stopOutgoing)

const outgoing = computed(() => {
  const ahead = props.repo.ahead ?? 0
  if (readOnly.value || props.repo.detached || props.repo.upstream == null || ahead <= 0) return null
  const state = outgoingList.value
  const commits = state.commits.slice(0, OUTGOING_SHOWN)
  return {
    total: ahead,
    commits,
    more: Math.max(0, ahead - commits.length),
    error: state.error,
    loading: state.loading,
  }
})
// The left column has something to show: files, the commits to send, or the truncation note.
const hasLeft = computed(() => props.repo.files.length > 0 || outgoing.value !== null || props.repo.files_truncated || !!editorError.value)

const asking = ref(false)
const claudeError = ref<string | null>(null)
// The session made for this merge: a failed send is retried in it, not in a new one.
let askSessionId: string | null = null
watch(merging, (now) => {
  if (!now) {
    claudeError.value = null
    askSessionId = null
  }
})
async function askClaude(): Promise<void> {
  asking.value = true
  claudeError.value = null
  try {
    askSessionId ??= (await sessions.create(props.projectId)).session_id
    const id = askSessionId
    await sendMessage(id, conflictPrompt(props.repo, name.value))
    const current = router.currentRoute.value
    const projectQuery = current.name === 'project' && String(current.params.id) === String(props.projectId) ? current.query : {}
    await router.push(wideScreen.value
      ? { name: 'project', params: { id: String(props.projectId) }, query: { ...projectQuery, visao: 'git', sessao: id } }
      : { name: 'session', params: { id } })
  } catch (e) {
    claudeError.value = errorMessage(e)
  } finally {
    asking.value = false
  }
}

const editorError = ref<string | null>(null)
async function editor(file: RepoFile): Promise<void> {
  editorError.value = null
  try {
    await openInEditor(`${props.repo.path}/${file.path}`)
  } catch (e) {
    editorError.value = errorMessage(e)
  }
}

const moreOpen = ref(false)
const moreButton = ref<HTMLButtonElement | null>(null)
const hasUpstream = computed(() => props.repo.upstream != null)
/** Why Baixar or Enviar is off, in the same words as Mesclar; null when it is on. */
function networkReason(verb: 'baixar' | 'enviar', nothing: string): string | null {
  if (readOnly.value) return readOnly.value
  if (merging.value) return `Conclua ou aborte o merge antes de ${verb}`
  if (props.repo.detached) return `O HEAD está solto: não há branch para ${verb}.`
  if (!hasUpstream.value) {
    return (state.value?.remotes.length ?? 0) > 0 ? 'Esta branch não acompanha nenhuma branch remota. Use Publicar.' : 'Este repositório não tem remoto.'
  }
  if (verb === 'baixar' && state.value?.no_merge) return state.value.no_merge
  return (verb === 'baixar' ? (props.repo.behind ?? 0) : (props.repo.ahead ?? 0)) > 0 ? null : nothing
}
const pullReason = computed(() => networkReason('baixar', 'Nada para baixar'))
const pushReason = computed(() => networkReason('enviar', 'Nada para enviar'))
const canPull = computed(() => pullReason.value === null)
const canPush = computed(() => pushReason.value === null)
const pullTitle = computed(() => pullReason.value ?? 'Baixar (pull)')
const pushTitle = computed(() => pushReason.value ?? 'Enviar (push)')
const aheadCount = computed(() => props.repo.ahead ?? 0)
const behindCount = computed(() => props.repo.behind ?? 0)
// Closed, only what there is to do shows; open, both are there, off when there is nothing to do.
const showPull = computed(() => open.value || behindCount.value > 0)
const showPush = computed(() => open.value || aheadCount.value > 0)
const commitsLabel = (n: number) => (n === 1 ? '1 commit' : `${n} commits`)
const pullLabel = computed(() => (behindCount.value > 0 ? `Baixar ${commitsLabel(behindCount.value)}` : 'Baixar'))
const pushLabel = computed(() => (aheadCount.value > 0 ? `Enviar ${commitsLabel(aheadCount.value)}` : 'Enviar'))
const quietRow = computed(() => props.quiet && !open.value)
const syncTitle = computed(() => (sync.value.kind === 'diverged' ? `${sync.value.behind} para baixar, ${sync.value.ahead} para enviar` : undefined))

const rootEl = ref<HTMLElement | null>(null)
/** Whether the focus is on this row's button (a button the row takes away when its job is done). */
function focusIsOn(test: string): boolean {
  const el = rootEl.value?.querySelector(`[data-test="${test}"]`)
  return !!el && el === document.activeElement
}
const focusLost = () => !document.activeElement || document.activeElement === document.body
const toggleOfRepo = () => [...document.querySelectorAll<HTMLElement>('[data-test="scm-repo"]')]
  .find((el) => el.dataset.repo === props.repo.path)?.querySelector<HTMLElement>('[data-test="scm-repo-toggle"]') ?? null
/**
 * The Baixar or Enviar that worked leaves the row, and with it the focus. The row may be mounted again
 * in the other group of the list, so the repository's name is looked up by path, not by ref.
 */
async function focusToggleAfter(hadFocus: boolean): Promise<void> {
  if (!hadFocus) return
  for (let tries = 0; tries < 2; tries++) {
    await nextTick()
    const toggle = toggleOfRepo()
    if (!toggle) continue
    if (focusLost()) toggle.focus()
    return
  }
}

/** Pull and sync change the files: a running session is asked about first. */
async function bringIn(kind: 'pull' | 'sync'): Promise<void> {
  if (busyKind.value) return
  const hadFocus = focusIsOn('repo-pull')
  if (running.value) {
    const ok = await ask({
      title: kind === 'pull' ? 'Baixar agora?' : 'Sincronizar agora?',
      confirmLabel: kind === 'pull' ? 'Baixar mesmo assim' : 'Sincronizar mesmo assim',
      tone: 'warn', running: running.value, repoName: name.value, lines: [runningLine(kind)],
    })
    if (!ok) return
  }
  const done = await act(kind)
  if (done?.conflicts) open.value = true
  if (done) await focusToggleAfter(hadFocus)
}

async function pushNow(): Promise<void> {
  if (busyKind.value) return
  const hadFocus = focusIsOn('repo-push')
  if (await act('push')) await focusToggleAfter(hadFocus)
}

async function publishNow(): Promise<void> {
  if (!busyKind.value && !action.value.disabled) await act('publish')
}

/** Back to the "…" button after the menu closes. */
function closeMore(restoreFocus = true): void {
  moreOpen.value = false
  if (restoreFocus) void nextTick(() => moreButton.value?.focus())
}

async function fetchNow(): Promise<void> {
  closeMore()
  await act('fetch-repo')
}

async function copyPath(): Promise<void> {
  closeMore()
  try {
    await navigator.clipboard.writeText(props.repo.path)
  } catch {
    // Without clipboard access nothing is copied.
  }
}

function showHistory(): void {
  closeMore()
  emit('history')
}

function startMerge(): void {
  // The focus goes to the branch list that opens, not back to the "..." button.
  closeMore(false)
  menu.value = 'merge'
}

function refreshNow(): void {
  closeMore()
  void details.load(props.projectId)
}

function abortFromMenu(): void {
  closeMore()
  void abortMerge()
}

/** What the wide button does; a kind without a handler leaves the button off. */
const handlers: Partial<Record<PrimaryKind, () => void>> = {
  commit: () => void commit(),
  'merge-continue': () => void finishMerge(),
  pull: () => void bringIn('pull'),
  sync: () => void bringIn('sync'),
  push: () => void pushNow(),
  publish: () => void publishNow(),
}
function runPrimary(): void {
  // Ctrl+Enter reaches here too: an action that is off (or busy) does nothing, of any kind.
  if (action.value.disabled || busyKind.value) return
  handlers[action.value.kind]?.()
}

function onMessageKeydown(event: KeyboardEvent): void {
  if (event.key === 'Enter' && (event.ctrlKey || event.metaKey) && !event.isComposing) {
    event.preventDefault()
    // Only the commit and the end of a merge: pull, push, sync and publish go through the
    // network, and a shortcut typed into the message field must not reach out to the remote.
    if (action.value.kind === 'commit' || action.value.kind === 'merge-continue') runPrimary()
  }
}

// The tooltips of the icons that can be off say why. An action in progress comes after the
// read-only reason, which does not go away when the action ends.
const branchTitle = computed(() => {
  if (readOnly.value) return readOnly.value
  if (merging.value) return 'Conclua ou aborte o merge antes de trocar de branch'
  if (busy.value) return busy.value
  return 'Trocar de branch'
})
/** Why Mesclar is off, shown in the menu; null when it is on. */
const mergeReason = computed(() => {
  if (readOnly.value) return readOnly.value
  if (busy.value) return busy.value
  if (merging.value) return 'Já há um merge em andamento'
  if (state.value?.no_merge) return state.value.no_merge
  if (!props.repo.head) return 'Ainda não há commits.'
  return null
})

const networkIdle = 'border-line-strong text-fg-muted'
const networkActive = 'border-fg-muted text-fg'
const networkButton = 'inline-flex h-8 shrink-0 cursor-pointer items-center justify-center gap-1 rounded-md border bg-panel px-2 text-xs font-medium hover:border-fg-muted hover:bg-elevated hover:text-fg focus-visible:outline-2 focus-visible:outline-primary disabled:cursor-default disabled:opacity-50 disabled:hover:bg-panel pointer-coarse:h-11 pointer-coarse:px-3 pointer-coarse:text-sm'

// For the tasks that fill this component further (branch menu, merge, conflicts, sync).
defineExpose({ ask, act, handlers })
</script>

<template>
  <li
    ref="rootEl"
    data-test="scm-repo"
    :data-repo="repo.path"
    :data-open="String(open)"
    :data-quiet="String(quiet)"
    class="@container relative flex min-w-0 flex-col"
    :class="open ? 'rounded-xl border border-line-strong bg-panel' : 'border-b border-line'"
  >
    <!-- Narrow, the first line is the name and the menu, and the second the branch, the state and what to do about it. -->
    <div
      class="flex flex-wrap items-center gap-x-2 gap-y-1.5 px-2 py-1.5"
      :class="[REPO_ROW_GRID, quietRow ? 'min-h-9 @3xl:min-h-[2.375rem]' : 'min-h-10 @3xl:min-h-[2.875rem]', open ? 'rounded-t-xl border-b border-line bg-card' : 'rounded-md hover:bg-panel']"
    >
      <button type="button" data-test="scm-repo-toggle" :title="name" :aria-expanded="open" class="order-1 flex min-w-0 flex-[1_1_calc(100%-3.5rem)] cursor-pointer items-center gap-1.5 rounded py-0.5 text-left focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary @xl:order-none @xl:max-w-[35%] @xl:flex-none @3xl:col-span-2 @3xl:max-w-none @3xl:gap-3.5 pointer-coarse:min-h-11" @click="open = !open">
        <span class="flex w-3.5 shrink-0 justify-center"><IconChevron :open="open" :size="12" class="text-fg-subtle" /></span>
        <RepoName :name="name" :quiet="quietRow" />
        <span v-if="readOnly" data-test="read-only-tag" class="ml-1 text-xs text-fg-subtle">só leitura</span>
      </button>
      <div class="order-3 flex min-w-0 items-center gap-2 @xl:order-none @xl:max-w-56 @3xl:max-w-full" :class="merging ? 'max-w-full' : 'max-w-[60%]'">
        <slot name="branch" :branch="branchName" :dirty="dirty">
          <button
            ref="chip"
            type="button"
            data-test="branch-chip"
            :disabled="!!readOnly || !!busyKind || preparingMerge || merging"
            :title="branchTitle"
            class="h-7 min-w-0 cursor-pointer truncate rounded-md border border-line-strong bg-panel px-2 font-mono text-xs text-fg-muted hover:bg-elevated hover:text-fg focus-visible:outline-2 focus-visible:outline-primary disabled:cursor-default disabled:border-line disabled:hover:bg-transparent pointer-coarse:h-11"
            @click="menu = 'switch'"
          ><span data-test="scm-branch" :title="repo.detached ? 'HEAD solto' : undefined">{{ branchName }}</span></button>
          <span v-if="merging" data-test="merging-tag" class="flex shrink-0 items-center gap-1 text-xs text-warning-soft"><IconAlert :size="12" />merge em andamento</span>
        </slot>
      </div>
      <RepoStateBadges class="order-4 @xl:order-none" :sync="sync" :changes="repo.changed.staged + repo.changed.unstaged + repo.changed.untracked" :error="!!repo.error || !!error" :title="syncTitle" />
      <div v-if="!repo.error" class="contents">
        <div class="order-5 ml-auto flex items-center justify-end gap-1.5 empty:hidden @xl:order-none @3xl:col-start-5 @3xl:empty:flex">
          <button
            v-if="showPull"
            type="button"
            data-test="repo-pull"
            :class="[networkButton, behindCount > 0 ? networkActive : networkIdle]"
            :disabled="!!busyKind || !canPull"
            :aria-label="pullLabel"
            :title="pullTitle"
            @click="bringIn('pull')"
          >Baixar <span v-if="behindCount > 0" data-test="repo-pull-count" class="tabular-nums">{{ behindCount }}</span></button>
          <button
            v-if="showPush"
            type="button"
            data-test="repo-push"
            :class="[networkButton, aheadCount > 0 ? networkActive : networkIdle]"
            :disabled="!!busyKind || !canPush"
            :aria-label="pushLabel"
            :title="pushTitle"
            @click="pushNow"
          >Enviar <span v-if="aheadCount > 0" data-test="repo-push-count" class="tabular-nums">{{ aheadCount }}</span></button>
        </div>
        <button ref="moreButton" type="button" data-test="repo-more" :class="GIT_ICON" class="order-2 @xl:order-none @3xl:col-start-6" aria-haspopup="menu" :aria-expanded="moreOpen" :aria-label="`Mais ações de ${name}`" title="Mais ações" @click="moreOpen = !moreOpen">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><circle cx="5" cy="12" r="1.8" /><circle cx="12" cy="12" r="1.8" /><circle cx="19" cy="12" r="1.8" /></svg>
        </button>
      </div>
    </div>

    <BranchMenu
      v-if="menu"
      :project-id="projectId"
      :repo="repo"
      :mode="menu"
      :can-merge="!state?.no_merge && !!repo.head"
      @close="(restore) => closeMenu(restore !== false)"
      @switch="switchTo"
      @merge="mergeIn"
      @create="(initial) => { menu = null; creating = { initial, error: null } }"
    />

    <ScmRepoMenu
      v-if="moreOpen"
      :merging="merging && !readOnly"
      :can-fetch="hasUpstream && !busyKind"
      :can-merge="mergeReason === null"
      :merge-reason="mergeReason"
      :can-refresh="!busyKind"
      @close="(restore) => closeMore(restore !== false)"
      @history="showHistory"
      @merge="startMerge"
      @fetch="fetchNow"
      @refresh="refreshNow"
      @copy="copyPath"
      @abort="abortFromMenu"
    />

    <!-- Outside the body: the error of a fetch must show with the repository collapsed too. -->
    <div v-if="error" data-test="scm-error-area" class="flex flex-col gap-1.5 px-3 py-2">
      <div data-test="scm-error" role="alert" class="flex items-start gap-1.5 text-[0.8125rem] leading-normal text-diff-del-fg">
        <span class="min-w-0 grow">{{ error.message }}
          <button v-if="error.output" type="button" data-test="show-output" :class="GIT_MORE" @click="showOutput = !showOutput">{{ showOutput ? 'Esconder saída do git' : 'Ver saída do git' }}</button>
        </span>
        <button type="button" data-test="dismiss-error" :class="GIT_ICON" aria-label="Fechar aviso" @click="ops.dismiss(repo.path)"><IconClose :size="12" /></button>
      </div>
      <pre v-if="showOutput" data-test="scm-error-output" class="m-0 max-h-48 overflow-auto rounded-md border border-line bg-bg p-2 font-mono text-xs whitespace-pre-wrap text-fg-muted">{{ error.output }}</pre>
    </div>

    <p v-if="repo.error" data-test="scm-repo-error" role="alert" class="m-0 px-3 py-2 text-[0.8125rem] text-diff-del-fg">{{ repo.error }}</p>
    <div v-else-if="open" data-test="scm-body" class="@container flex min-w-0 flex-col gap-3 px-3 py-3">
      <p v-if="readOnly" data-test="read-only-note" class="m-0 text-[0.8125rem] leading-normal text-fg-muted">{{ readOnly }}</p>
      <template v-else>
        <slot name="merge-banner">
          <MergeBanner v-if="merging" :repo="repo" :busy="!!busyKind" :asking="asking" @ask="askClaude" @abort="abortMerge" />
          <p v-if="claudeError" role="alert" class="m-0 text-[0.8125rem] text-diff-del-fg">{{ claudeError }}</p>
        </slot>
      </template>
      <!-- The commit box comes first in the DOM (and in the tab order) and sits on the right when the container is wide. -->
      <div class="grid min-w-0 grid-cols-1 gap-x-6 gap-y-3" :class="readOnly ? '' : hasLeft ? '@3xl:grid-cols-[minmax(0,1fr)_21rem] @3xl:items-start' : '@3xl:max-w-[21rem]'">
        <div v-if="!readOnly" data-test="scm-commit-box" class="flex min-w-0 flex-col gap-2" :class="hasLeft ? '@3xl:col-start-2 @3xl:row-start-1' : ''">
          <template v-if="dirty || merging">
            <div class="flex items-baseline gap-3">
              <label :for="messageId" data-test="commit-caption" class="min-w-0 truncate text-sm font-medium text-fg">{{ merging ? 'Merge' : 'Commit' }} em {{ branchName }}</label>
              <span v-if="nearLimit" data-test="commit-counter" class="ml-auto shrink-0 text-xs text-fg tabular-nums">{{ message.length.toLocaleString('pt-BR') }} de {{ MESSAGE_MAX.toLocaleString('pt-BR') }}</span>
            </div>
            <textarea
              :id="messageId"
              v-model="message"
              data-test="commit-message"
              :aria-label="`Mensagem do commit em ${name}`"
              :placeholder="merging ? 'Mensagem do commit do merge' : 'Mensagem do commit'"
              :aria-keyshortcuts="mac ? 'Meta+Enter' : 'Control+Enter'"
              :aria-describedby="showHint ? hintId : undefined"
              :maxlength="MESSAGE_MAX"
              class="field field-grow block resize-y text-sm"
              :style="{ '--rows': 3, '--max-rows': 14 }"
              @keydown="onMessageKeydown"
            />
          </template>
          <div v-if="dirty || merging || busy || action.kind !== 'commit'" class="flex flex-wrap items-center gap-2">
            <span v-if="showHint" :id="hintId" data-test="commit-hint" class="flex items-center gap-1 pointer-coarse:hidden" :title="`${modifierName}+Enter faz o commit`">
              <kbd class="rounded-md border border-line-strong px-1.5 py-px font-sans text-xs text-fg-muted">{{ modifierName }}</kbd>
              <kbd class="rounded-md border border-line-strong px-1.5 py-px font-sans text-xs text-fg-muted">Enter</kbd>
              <span class="sr-only">faz o commit</span>
            </span>
            <span class="flex-1 @max-md:hidden" />
            <ScmPrimaryButton class="@max-md:w-full" :action="action" :busy="busy" :available="!!handlers[action.kind]" @run="runPrimary" />
          </div>
          <p v-else data-test="no-changes" class="m-0 text-[0.8125rem] text-fg-muted">Nenhuma alteração local.</p>
          <p v-if="(dirty || merging) && state?.has_hooks" data-test="hooks-note" class="m-0 text-[0.8125rem] text-fg-muted">Este repositório tem hooks. O commit feito pelo app não os executa.</p>
          <p v-if="(dirty || merging) && state?.gpgsign" data-test="gpg-note" class="m-0 text-[0.8125rem] text-fg-muted">Seu git pede commits assinados. O commit feito pelo app sai sem assinatura.</p>
        </div>
        <div v-if="hasLeft" class="flex min-w-0 flex-col gap-3 @3xl:col-start-1 @3xl:row-start-1">
          <p v-if="editorError" role="alert" class="m-0 text-[0.8125rem] text-diff-del-fg">{{ editorError }}</p>
          <slot name="groups" :revision="revision" :read-only="!!readOnly" :disabled="!!busyKind" :discard="discard" :editor="editor">
            <ScmFileGroup v-if="conflictFiles.length" :project-id="projectId" :repo="repo" group="conflict" title="Em conflito" :files="conflictFiles" :revision="revision" :read-only="!!readOnly" :disabled="!!busyKind" :conflict-labels="conflictLabels" @editor="editor">
              <template #group-actions />
              <template v-if="!merging" #note>
                <p data-test="conflict-outside-note" class="m-0 pl-5 text-[0.8125rem] leading-normal text-fg-muted">Há conflitos fora de um merge. Resolva pelo terminal.</p>
              </template>
              <template #file-actions="{ file }">
                <button v-if="merging" type="button" data-test="file-resolve" :class="GIT_ICON" :disabled="!!busyKind" aria-label="Marcar como resolvido" title="Marcar como resolvido" @click="act('resolve', { paths: [file.path] })">
                  <IconCheck :size="14" />
                </button>
              </template>
            </ScmFileGroup>
            <!-- During a merge, what is staged is the merge itself: unstaging or discarding it would undo the resolution. -->
            <ScmFileGroup v-if="staged.length" :project-id="projectId" :repo="repo" :group="merging ? 'ready' : 'staged'" :title="merging ? 'Prontos para o merge' : 'Preparados'" :files="staged" :revision="revision" :read-only="!!readOnly" :disabled="!!busyKind" @stage="(p) => act('stage', { paths: p })" @unstage="(p) => act('unstage', { paths: p })" @discard="discard" @editor="editor">
              <template v-if="merging" #group-actions />
              <template v-if="merging" #file-actions />
            </ScmFileGroup>
            <ScmFileGroup v-if="changes.length" :project-id="projectId" :repo="repo" group="changes" title="Alterações" :files="changes" :revision="revision" :read-only="!!readOnly" :disabled="!!busyKind" @stage="(p) => act('stage', { paths: p })" @unstage="(p) => act('unstage', { paths: p })" @discard="discard" @editor="editor" />
          </slot>
          <section v-if="outgoing" data-test="scm-outgoing" class="flex flex-col">
            <div class="flex min-h-8 items-center gap-1.5 px-1">
              <h3 class="m-0 text-[0.8125rem] font-semibold text-fg">Para enviar</h3>
              <span data-test="scm-outgoing-count" class="shrink-0 text-xs text-fg-subtle tabular-nums">{{ outgoing.total }}</span>
              <span class="flex-1" />
              <span class="truncate text-xs text-fg-muted">o que vai para o remoto</span>
            </div>
            <p v-if="outgoing.loading" data-test="scm-outgoing-loading" class="m-0 h-7 px-1 text-[0.8125rem] leading-7 text-fg-muted">Carregando…</p>
            <p v-else-if="outgoing.error" data-test="scm-outgoing-error" role="alert" class="m-0 px-1 py-1 text-[0.8125rem] leading-normal text-diff-del-fg">{{ outgoing.error }}
              <button type="button" data-test="scm-outgoing-retry" :class="GIT_MORE" @click="loadOutgoing">Tentar novamente</button>
            </p>
            <template v-else>
              <ul class="m-0 flex list-none flex-col p-0">
                <li v-for="c in outgoing.commits" :key="c.full_hash" data-test="scm-outgoing-commit" class="flex h-7 min-w-0 items-center gap-2 px-1 text-[0.8125rem] text-fg" :title="c.subject">
                  <span class="w-[3.75rem] shrink-0 font-mono text-xs text-fg-muted">{{ c.hash }}</span>
                  <span class="truncate">{{ c.subject }}</span>
                </li>
              </ul>
              <button v-if="outgoing.more > 0" type="button" data-test="scm-outgoing-more" :class="GIT_MORE" class="self-start" @click="emit('history')">e mais {{ outgoing.more }} no histórico</button>
            </template>
          </section>
          <p v-if="repo.files_truncated" class="m-0 text-[0.8125rem] text-fg-muted">Há mais arquivos alterados do que a lista mostra.</p>
        </div>
      </div>
    </div>
    <ScmConfirm v-if="pending" :confirmation="pending.value" @confirm="answer(true)" @cancel="answer(false)" />
    <CreateBranchDialog
      v-if="creating"
      :from="branchName"
      :sha="repo.head"
      :changes="changedPaths"
      :initial="creating.initial"
      :error="creating.error"
      :busy="busyKind === 'branch'"
      @submit="createBranch"
      @cancel="closeCreating"
    />
  </li>
</template>
