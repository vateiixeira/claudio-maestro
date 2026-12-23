<script setup lang="ts">
import { REQUEST_EXAMPLES } from '../conversation/requestExamples'
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { RouterLink, useRouter } from 'vue-router'
import MentionMirror from './conversation/MentionMirror.vue'
import SuggestionMenu, { type SuggestionAnchor } from './conversation/SuggestionMenu.vue'
import BypassConfirmDialog from './session/BypassConfirmDialog.vue'
import ClaudeCliFooter from './session/ClaudeCliFooter.vue'
import CodexCliFooter from './session/CodexCliFooter.vue'
import OptionMenu, { type MenuOption } from './session/OptionMenu.vue'
import { errorMessage, getAppState, listProviders, sendMessage, updateSession } from '../api/http'
import { type DraftImage, IMAGE_TYPES, attachImages, base64Of, filesFrom, formatSize } from '../conversation/images'
import { useDictation } from '../conversation/dictation'
import { useComposerSuggestions } from '../conversation/useComposerSuggestions'
import { rememberSentImages } from '../conversation/localImages'
import { setPendingDraft } from '../conversation/pendingDrafts'
import { groupOptionLabel, selectorGroups } from '../groupList'
import { clearDraft, loadDraft, loadLastProject, saveDraft, saveLastProject, type ConversationDraft } from '../newConversationDraft'
import { ALL_EFFORTS, ALL_MODES, CODEX_EFFORTS, codexDefaultModel, codexEffortLevels, EFFORT_LABELS, KIMI_EFFORTS, MODE_LABELS, PROVIDER_NAMES } from '../sessionOptions'
import { repoLabel, useGitStore } from '../stores/git'
import { useGroupsStore } from '../stores/groups'
import { useModelsStore } from '../stores/models'
import { useCodexCliStore } from '../stores/codexCli'
import { useNewConversationStore } from '../stores/newConversation'
import { useProjectsStore } from '../stores/projects'
import { useSessionsStore } from '../stores/sessions'
import type { AgentProvider, Effort, PermissionMode, ProviderInfo, SessionUpdate } from '../types/api'
import { agentIdentity } from '../identity'
import KindMark from './ui/KindMark.vue'
import ProjectMark from './ui/ProjectMark.vue'
import { BTN_PRIMARY, BTN_QUIET } from './ui/buttonStyles'
import IconChevron from './icons/IconChevron.vue'
import IconClose from './icons/IconClose.vue'
import IconExpand from './icons/IconExpand.vue'

const store = useNewConversationStore()
const projects = useProjectsStore()
const sessions = useSessionsStore()
const models = useModelsStore()
const codexCli = useCodexCliStore()
const groups = useGroupsStore()
const git = useGitStore()
const router = useRouter()

// Defaults saved in the Preferências: they are what a conversation uses when the draft leaves a field on "Padrão".
// The backend applies them when the session is created; here they only label the buttons.
const prefModel = ref<string | null>(null)
const prefEffort = ref<Effort | null>(null)
const prefMode = ref<PermissionMode | null>(null)
// The Kimi defaults of the Preferências, used to label the buttons of a Kimi conversation.
const prefKimiModel = ref<string | null>(null)
const prefKimiEffort = ref<Effort | null>(null)
const prefCodexModel = ref<string | null>(null)
const prefCodexEffort = ref<Effort | null>(null)
const prefCodexMode = ref<PermissionMode | null>(null)
getAppState()
  .then((state) => {
    const prefs = (state as { preferences?: Record<string, unknown> } | null)?.preferences
    if (!prefs || typeof prefs !== 'object') return
    prefModel.value = typeof prefs.new_session_model === 'string' && prefs.new_session_model.trim() !== '' ? prefs.new_session_model : null
    prefEffort.value = ALL_EFFORTS.find((e) => e === prefs.new_session_effort) ?? null
    prefMode.value = ALL_MODES.find((m) => m === prefs.new_session_mode) ?? null
    prefKimiModel.value = typeof prefs.kimi_new_session_model === 'string' && prefs.kimi_new_session_model.trim() !== '' ? prefs.kimi_new_session_model : null
    prefKimiEffort.value = KIMI_EFFORTS.find((e) => e === prefs.kimi_new_session_effort) ?? null
    prefCodexModel.value = typeof prefs.codex_new_session_model === 'string' && prefs.codex_new_session_model.trim() !== '' ? prefs.codex_new_session_model : null
    prefCodexEffort.value = CODEX_EFFORTS.find((e) => e === prefs.codex_new_session_effort) ?? null
    prefCodexMode.value = ALL_MODES.find((m) => m === prefs.codex_new_session_mode) ?? null
  })
  .catch(() => {}) // without them the buttons say "Padrão", as before

const available = computed(() => projects.projects.filter((p) => p.available))
const draft = ref<ConversationDraft>(loadDraft())
// The provider choice also keeps the provider of a draft restored before the request finishes.
const providers = ref<ProviderInfo[]>([])
const provider = computed(() => draft.value.provider)
const providerOptions = computed(() => (Object.keys(PROVIDER_NAMES) as AgentProvider[]).filter((id) =>
  id === 'claude' || providers.value.some((entry) => entry.id === id && entry.enabled && entry.available),
))
const providerModels = computed(() => models.modelsFor(provider.value))
// Branch of the chosen project, read where the Painel reads it. Without a repository nothing is shown.
watch(() => draft.value.projectId, (id) => { if (id != null) git.ensure(id) }, { immediate: true })
const branch = computed(() => {
  const repo = draft.value.projectId == null ? undefined : git.reposFor(draft.value.projectId)[0]
  return repo ? repoLabel(repo) : null
})
const images = ref<DraftImage[]>([])
const error = ref<string | null>(null)
const submitting = ref(false)
// Once the session exists it is kept across attempts, so a retry does not create a second one.
const createdId = ref<string | null>(null)

watch(provider, (value) => {
  void models.ensureFor(value)
  if (value === 'codex') void codexCli.load()
}, { immediate: true })

function selectProvider(value: AgentProvider) {
  if (value === provider.value || createdId.value !== null) return
  draft.value.provider = value
  draft.value.model = null
  draft.value.effort = null
  draft.value.permissionMode = null
}

if (store.presetProvider && !draft.value.prompt && !draft.value.title) selectProvider(store.presetProvider)

listProviders()
  .then((list) => { providers.value = Array.isArray(list) ? list : [] })
  .catch(() => {})
  .finally(() => {
    if (providerOptions.value.includes(provider.value)) return
    selectProvider('claude')
    error.value = 'O agente do rascunho está indisponível. O Claude foi selecionado.'
  })
// Mode the session was created in, as the backend answered (the saved default or the CLI's).
const createdMode = ref<PermissionMode | null>(null)
const optionsApplied = ref(false)
// Why the title and options were not applied, for the message shown if the user leaves before a retry.
const optionsError = ref<string | null>(null)
const fileInput = ref<HTMLInputElement | null>(null)
const fullscreen = ref(false)
const promptEl = ref<HTMLTextAreaElement | null>(null)
const dialogEl = ref<HTMLElement | null>(null)
// Where focus was before the modal opened; it goes back there when the modal closes.
const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null
const lastProject = loadLastProject()

// The project: the one asked for, else the draft's, else the last used, else the first available. Never one that is gone.
function pickProject() {
  const ids = available.value.map((p) => p.id)
  const wanted = [store.presetProjectId, draft.value.projectId, lastProject].find((id) => id != null && ids.includes(id))
  draft.value.projectId = wanted ?? ids[0] ?? null
}
// Every group is an option, the ones visible in the chosen project first: a conversation may start in a group
// created in another project.
const projectGroups = computed(() =>
  draft.value.projectId == null ? [] : selectorGroups(groups.groups, sessions.all, draft.value.projectId),
)
// The group: the one asked for (`null` = none, whatever the draft says), else the draft's, when it exists.
// While the groups are still loading nothing is known, so the choice is kept as it is and
// picked again once they arrive.
function pickGroup() {
  const wanted = store.presetGroupId === undefined ? draft.value.groupId : store.presetGroupId
  if (!groups.loaded) {
    draft.value.groupId = wanted
    return
  }
  const ids = projectGroups.value.map((g) => g.id)
  draft.value.groupId = wanted != null && ids.includes(wanted) ? wanted : null
}
onMounted(async () => {
  pickProject()
  pickGroup()
  await nextTick()
  promptEl.value?.focus()
})
watch(draft, (value) => saveDraft(value), { deep: true })
watch(
  () => groups.loaded,
  (loaded) => {
    if (loaded && createdId.value === null) pickGroup()
  },
)
// Projects that load after the modal opened, or one that becomes unavailable while it is open.
watch(available, () => {
  if (!available.value.some((p) => p.id === draft.value.projectId)) {
    pickProject()
    pickGroup()
  }
})
// A group removed while the modal is open.
watch(
  () => projectGroups.value.map((g) => g.id),
  (ids) => {
    if (groups.loaded && draft.value.groupId != null && !ids.includes(draft.value.groupId)) draft.value.groupId = null
  },
)

// The name and the group are rarely chosen: they stay folded until asked for, or when the draft (or who opened this
// window) already has one of them.
const moreOpen = ref(draft.value.title.trim() !== '')
watch(() => draft.value.groupId, (id) => { if (id != null) moreOpen.value = true }, { immediate: true })

// The ways to start show while the field is empty: choosing one only writes it, so the person can finish the sentence.
const showExamples = computed(() => draft.value.prompt === '' && images.value.length === 0 && !dictation.recording.value)
async function useExample(prompt: string) {
  draft.value.prompt = prompt
  await nextTick()
  promptEl.value?.focus()
  promptEl.value?.setSelectionRange(prompt.length, prompt.length)
}

const INHERIT = 'inherit-default'
const savedModel = computed(() => ({ claude: prefModel.value, kimi: prefKimiModel.value, codex: prefCodexModel.value })[provider.value])
const configuredCodexModel = computed(() => codexDefaultModel(models.codexModels, codexCli.info?.default_model))
const selectedModel = computed(() => {
  const value = draft.value.model ?? savedModel.value
  if (value) return providerModels.value.find((entry) => entry.value === value)
  return provider.value === 'codex' ? configuredCodexModel.value : undefined
})
const modelText = computed(() => {
  const explicit = draft.value.model ?? savedModel.value
  if (explicit) return selectedModel.value?.displayName ?? explicit
  if (provider.value !== 'codex') return 'Padrão'
  const fallback = selectedModel.value?.displayName ?? codexCli.info?.default_model
  return fallback ? `Padrão, ${fallback}` : 'Padrão'
})
const modelOptions = computed<MenuOption[]>(() => [
  { value: INHERIT, label: 'Padrão' },
  ...providerModels.value.filter((entry) => entry.value !== 'default')
    .map((entry) => ({ value: entry.value, label: entry.displayName, description: entry.description })),
])
const effortLevels = computed(() => {
  if (provider.value === 'codex') return codexEffortLevels(selectedModel.value)
  return provider.value === 'kimi' ? KIMI_EFFORTS : ALL_EFFORTS
})
const effortText = computed(() => {
  const saved = { claude: prefEffort.value, kimi: prefKimiEffort.value, codex: prefCodexEffort.value }[provider.value]
  const value = draft.value.effort ?? saved
  if (value && (provider.value !== 'codex' || effortLevels.value.includes(value))) return `Raciocínio ${EFFORT_LABELS[value]}`
  const cliDefault = provider.value === 'codex'
    ? (draft.value.model || savedModel.value ? selectedModel.value?.defaultEffort : (codexCli.info?.default_effort ?? selectedModel.value?.defaultEffort))
    : null
  return cliDefault ? `Raciocínio padrão, ${EFFORT_LABELS[cliDefault]}` : 'Raciocínio padrão'
})
const effectiveMode = computed(() => draft.value.permissionMode ?? ({ claude: prefMode.value, kimi: null, codex: prefCodexMode.value })[provider.value])
const modeText = computed(() => {
  const value = effectiveMode.value
  return value ? MODE_LABELS[value] : 'Modo padrão'
})
const effortOptions = computed<MenuOption[]>(() => [
  { value: 'default', label: 'Padrão' },
  ...effortLevels.value.map((e) => ({ value: e, label: EFFORT_LABELS[e] })),
])
const modeOptions = computed<MenuOption[]>(() => [
  { value: 'default-account', label: provider.value === 'codex' ? 'Padrão das preferências' : 'Padrão da conta' },
  ...ALL_MODES.map((m) => ({ value: m, label: MODE_LABELS[m] })),
])

function selectModel(value: string) {
  draft.value.model = value === INHERIT ? null : value
  const effort = draft.value.effort
  if (provider.value === 'codex' && effort && !effortLevels.value.includes(effort)) draft.value.effort = null
}

// "Sem perguntas" runs every tool without asking, so choosing it opens a confirmation first.
const confirmingBypass = ref(false)
function selectMode(value: string) {
  if (value === 'bypassPermissions') {
    confirmingBypass.value = true
    return
  }
  draft.value.permissionMode = value === 'default-account' ? null : (value as PermissionMode)
}
function confirmBypass() {
  confirmingBypass.value = false
  draft.value.permissionMode = 'bypassPermissions'
}

// The session was created in "Sem perguntas" (saved default) while the user picked a safer mode here: if
// that mode is not applied, the conversation stays in bypass and has to say so. The created session's mode
// counts, not `prefMode`, which is missing when reading the preferences failed.
const BYPASS_WARNING = 'A conversa ficou no modo "Sem perguntas".'
const leftInBypass = computed(() => createdMode.value === 'bypassPermissions' && draft.value.permissionMode !== null && draft.value.permissionMode !== 'bypassPermissions')

const canSubmit = computed(() => !submitting.value && providerOptions.value.includes(provider.value) && draft.value.projectId != null && (draft.value.prompt.trim() !== '' || images.value.length > 0))

async function addFiles(files: File[]) {
  const { error: problem } = await attachImages(() => images.value, files)
  error.value = problem
}
function removeImage(id: number) {
  images.value = images.value.filter((i) => i.id !== id)
}
function onPick(event: Event) {
  const input = event.target as HTMLInputElement
  const files = Array.from(input.files ?? [])
  input.value = '' // picking the same file again must fire `change` again
  if (files.length) void addFiles(files)
}
// The overlay takes the drop of files, so one dropped anywhere on it is not opened by the browser.
// Text is left alone: dragging it into the prompt or the title keeps working.
function hasFiles(event: DragEvent) {
  return Boolean(event.dataTransfer?.types?.includes('Files'))
}
function onDragOver(event: DragEvent) {
  if (hasFiles(event)) event.preventDefault()
}
function onDrop(event: DragEvent) {
  if (!hasFiles(event)) return
  event.preventDefault()
  const files = filesFrom(event.dataTransfer)
  if (files.length) void addFiles(files)
}
function onPaste(event: ClipboardEvent) {
  const files = filesFrom(event.clipboardData)
  if (!files.length) return
  event.preventDefault()
  void addFiles(files)
}

const promptText = computed({
  get: () => draft.value.prompt,
  set: (value: string) => {
    draft.value.prompt = value
  },
})
// The menus read the commands and files of the chosen project; changing it resets the list and closes the menu.
const suggestions = useComposerSuggestions({
  controls: dialogEl,
  textarea: promptEl,
  text: promptText,
  scope: () => (draft.value.projectId != null ? { projectId: draft.value.projectId } : null),
  provider: () => provider.value,
})
// The highlight layer behind the prompt follows its scroll.
const promptScrollTop = ref(0)
function onPromptScroll() {
  promptScrollTop.value = promptEl.value?.scrollTop ?? 0
}
// The list is drawn `fixed` over the viewport, because the scrollable body (and the modal) would clip it.
// It opens below the field when that fits its full height (max-h-72 = 288 px), else on the side with more room.
const MENU_HEIGHT = 288
const MENU_GAP = 4
const MENU_MARGIN = 8
const menuPlacement = ref<'above' | 'below'>('below')
const menuAnchor = ref<SuggestionAnchor | null>(null)
function placeMenu() {
  const field = promptEl.value?.parentElement ?? promptEl.value
  if (!field) return
  const rect = field.getBoundingClientRect()
  const below = window.innerHeight - rect.bottom - MENU_GAP - MENU_MARGIN
  const above = rect.top - MENU_GAP - MENU_MARGIN
  const placement = below >= MENU_HEIGHT || below >= above ? 'below' : 'above'
  menuPlacement.value = placement
  const maxHeight = Math.max(96, Math.min(MENU_HEIGHT, placement === 'below' ? below : above))
  menuAnchor.value = {
    left: rect.left,
    width: rect.width,
    maxHeight,
    ...(placement === 'below' ? { top: rect.bottom + MENU_GAP } : { bottom: window.innerHeight - rect.top + MENU_GAP }),
  }
}
watch(
  () => suggestions.isOpen.value,
  (open) => {
    if (open) placeMenu()
  },
  { flush: 'sync' },
)

const dictation = useDictation({
  begin() {
    suggestions.close()
    const el = promptEl.value
    return { text: draft.value.prompt, cursor: el?.selectionStart ?? draft.value.prompt.length }
  },
  update(value, cursor) {
    draft.value.prompt = value
    const el = promptEl.value
    if (el) {
      el.value = value
      el.setSelectionRange(cursor, cursor)
    }
  },
})
function stopDictation() {
  if (dictation.recording.value) dictation.stop()
}
// Typing while dictating stops it, so it does not overwrite what was typed.
function onPromptInput() {
  stopDictation()
  suggestions.refresh()
}
// setSelectionRange (used by the dictation to place the cursor) fires `select`, so the event is
// ignored while recording: dictated text must never open the menus.
function onPromptSelect() {
  if (dictation.recording.value) return
  suggestions.refresh()
}
// The modal stays mounted while closed: closing it by any path stops the dictation.
watch(() => store.isOpen, (open) => { if (!open) stopDictation() })

function onPromptKey(event: KeyboardEvent) {
  if (suggestions.onKeydown(event)) return
  if (event.key !== 'Enter' || event.isComposing || event.keyCode === 229) return
  if (event.shiftKey) return // the browser inserts the line break
  event.preventDefault()
  if (event.ctrlKey || event.metaKey || event.altKey) {
    const el = event.target as HTMLTextAreaElement
    const start = el.selectionStart ?? draft.value.prompt.length
    const end = el.selectionEnd ?? start
    draft.value.prompt = draft.value.prompt.slice(0, start) + '\n' + draft.value.prompt.slice(end)
    void nextTick(() => el.setSelectionRange(start + 1, start + 1))
  } else {
    void submit()
  }
}

async function submit() {
  if (!canSubmit.value || suggestions.runLocalCommand()) return
  suggestions.close()
  if (images.value.length) {
    error.value = suggestions.attachmentError()
    if (error.value) return
  }
  stopDictation()
  submitting.value = true
  error.value = null
  const { projectId, groupId, title, prompt, model, effort, permissionMode } = draft.value
  if (createdId.value === null) {
    try {
      const created = await sessions.create(projectId!, groupId, provider.value)
      createdId.value = created.session_id
      createdMode.value = created.permission_mode ?? null
    } catch (e) {
      error.value = errorMessage(e)
      submitting.value = false
      return
    }
    saveLastProject(projectId!)
  }
  const sessionId = createdId.value
  // Title and options come before the first message, which must run with them. If they fail the
  // modal stays open with everything the user typed; the next attempt reuses the created session.
  if (!optionsApplied.value) {
    const changes: SessionUpdate = {}
    if (title.trim()) changes.title = title.trim()
    if (model) changes.model = model
    if (effort) changes.effort = effort
    else if (provider.value === 'codex' && model && prefCodexEffort.value && !effortLevels.value.includes(prefCodexEffort.value)) changes.effort = 'default'
    if (permissionMode) changes.permission_mode = permissionMode
    // The confirmation was given when the mode was chosen in this window.
    if (permissionMode === 'bypassPermissions') changes.confirm_bypass = true
    // A saved "Sem perguntas" default makes the session start in bypass; a safer mode chosen here must
    // reach it, so that one case gets a second try before the failure is reported.
    const attempts = leftInBypass.value ? 2 : 1
    try {
      if (Object.keys(changes).length) {
        for (let attempt = 1; ; attempt++) {
          try {
            await updateSession(sessionId, changes)
            break
          } catch (e) {
            if (attempt >= attempts) throw e
          }
        }
      }
      optionsApplied.value = true
    } catch (e) {
      optionsError.value = errorMessage(e)
      error.value = `A conversa foi criada, mas não foi possível aplicar o título e as opções. ${optionsError.value}${leftInBypass.value ? ` ${BYPASS_WARNING}` : ''} Clique em Iniciar conversa para tentar de novo.`
      submitting.value = false
      return
    }
  }
  const attached = [...images.value]
  // Registered before the request: the user item may arrive over the socket first.
  const forget = attached.length ? rememberSentImages(sessionId, attached.map((i) => ({ url: i.url, mediaType: i.mediaType, size: i.size }))) : () => {}
  void sendMessage(sessionId, prompt, attached.map((i) => ({ media_type: i.mediaType, data: base64Of(i) }))).catch((e) => {
    // The conversation may already be open: return the failed prompt to its composer.
    forget()
    setPendingDraft(sessionId, { text: prompt, error: errorMessage(e), images: attached })
  })
  finish()
  await router.push({ name: 'session', params: { id: sessionId } })
}

// Clears the saved draft and closes. The draft ref is left as is: changing it
// would make the watcher save it again. The next opening mounts a fresh modal.
function finish() {
  clearDraft()
  submitting.value = false
  store.close()
}
// The session was created but the title and options were not applied: it exists, empty, and has no
// delete route. Leaving the modal opens it with the prompt and the images waiting in its composer,
// so nothing stays orphaned or hidden.
async function leaveToCreated(sessionId: string) {
  const reason = optionsError.value ? ` ${optionsError.value}` : ''
  const bypass = leftInBypass.value ? ` ${BYPASS_WARNING}` : ''
  const message = `A conversa foi criada, mas não foi possível aplicar o título e as opções.${reason}${bypass} Envie a mensagem para começar e ajuste as opções aqui.`
  setPendingDraft(sessionId, { text: draft.value.prompt, error: message, images: images.value })
  finish()
  opener?.focus()
  await router.push({ name: 'session', params: { id: sessionId } })
}
// Neither Esc nor × closes the modal while a request is out.
function close() {
  if (submitting.value) return
  if (createdId.value !== null) {
    void leaveToCreated(createdId.value)
    return
  }
  store.close()
  opener?.focus()
}
function discard() {
  if (submitting.value) return
  if (createdId.value !== null) {
    void leaveToCreated(createdId.value)
    return
  }
  finish()
  opener?.focus()
}

// Tab stays inside the dialog: from the last control it wraps to the first, and back.
function onKeydown(event: KeyboardEvent) {
  if (event.key !== 'Tab' || !dialogEl.value) return
  const list = Array.from(dialogEl.value.querySelectorAll<HTMLElement>('button:not([disabled]):not([tabindex="-1"]), input:not([type=file]), select, textarea, a[href]'))
  const first = list[0]
  const last = list[list.length - 1]
  if (!first || !last) return
  const active = document.activeElement
  if (event.shiftKey && (active === first || !dialogEl.value.contains(active))) {
    event.preventDefault()
    last.focus()
  } else if (!event.shiftKey && (active === last || !dialogEl.value.contains(active))) {
    event.preventDefault()
    first.focus()
  }
}

const PICK = 'flex h-10 min-w-0 items-center gap-2 rounded-lg border border-line-strong pl-2.5 focus-within:outline-2 focus-within:outline-primary hover:bg-card pointer-coarse:h-11'
const SELECT = 'h-full min-w-0 flex-1 cursor-pointer truncate rounded-r-lg border-0 bg-transparent pr-2 text-sm text-fg outline-none [&>option]:bg-panel disabled:cursor-default disabled:opacity-60 pointer-coarse:text-base'
</script>

<template>
  <div class="dialog-overlay" @keydown.esc.prevent="close" @keydown="onKeydown" @mousedown.self.prevent @dragover="onDragOver" @drop="onDrop">
    <div
      ref="dialogEl"
      data-test="new-conversation-modal"
      role="dialog"
      aria-modal="true"
      aria-labelledby="nc-heading"
      class="dialog-panel flex max-h-full w-full flex-col"
      :class="fullscreen ? 'sm:h-full sm:max-w-none' : 'sm:max-w-2xl'"
    >
      <header class="flex shrink-0 items-center gap-1 pt-3.5 pr-3 pb-1 pl-4 sm:pl-5">
        <h2 id="nc-heading" class="m-0 grow text-lg font-semibold">Nova conversa</h2>
        <button type="button" :aria-label="fullscreen ? 'Sair da tela cheia' : 'Tela cheia'" class="flex size-9 cursor-pointer items-center justify-center rounded-lg text-fg-muted hover:bg-card hover:text-fg focus-visible:outline-2 focus-visible:outline-primary max-sm:hidden pointer-coarse:size-11" @click="fullscreen = !fullscreen"><IconExpand :size="14" /></button>
        <button type="button" data-test="nc-close" aria-label="Fechar" :disabled="submitting" class="flex size-9 cursor-pointer items-center justify-center rounded-lg text-fg-muted hover:bg-card hover:text-fg focus-visible:outline-2 focus-visible:outline-primary disabled:cursor-default disabled:opacity-40 pointer-coarse:size-11" @click="close"><IconClose :size="14" /></button>
      </header>

      <div v-if="available.length === 0" data-test="nc-no-projects" class="flex flex-col items-start gap-4 px-5 pt-2 pb-6">
        <p class="m-0 text-sm leading-relaxed text-fg-muted">Uma conversa acontece dentro da pasta de um projeto. Cadastre o primeiro para começar.</p>
        <RouterLink to="/projects/new" :class="BTN_PRIMARY" @click="close">Cadastrar projeto</RouterLink>
      </div>
      <template v-else>
        <div class="flex min-h-0 grow flex-col gap-4 overflow-y-auto px-4 pt-2 pb-4 sm:px-5" @scroll="suggestions.isOpen.value && placeMenu()">
          <div data-test="nc-frame" class="flex min-h-44 shrink-0 grow flex-col rounded-2xl border border-line-strong bg-card focus-within:border-fg-muted focus-within:ring-1 focus-within:ring-fg-muted">
            <div class="relative flex min-h-32 grow flex-col">
              <MentionMirror
                :text="draft.prompt"
                :mentions="suggestions.mentions.value"
                :hint="suggestions.argumentHint.value"
                :scroll-top="promptScrollTop"
                class="border border-transparent px-4 pt-4 pb-2 text-base leading-relaxed"
              />
              <textarea
                ref="promptEl"
                v-model="draft.prompt"
                data-test="nc-prompt"
                aria-label="Mensagem"
                placeholder="O que você quer fazer? Use / para comandos e @ para citar arquivos."
                role="combobox"
                aria-autocomplete="list"
                :aria-expanded="suggestions.isOpen.value"
                :aria-controls="suggestions.menuId"
                :aria-activedescendant="suggestions.isOpen.value && suggestions.items.value.length ? suggestions.optionId(suggestions.active.value) : undefined"
                class="relative min-h-32 grow resize-none rounded-t-2xl border border-transparent bg-transparent px-4 pt-4 pb-2 text-base leading-relaxed text-fg outline-none placeholder:text-fg-subtle"
                @input="onPromptInput"
                @scroll="onPromptScroll"
                @keydown="onPromptKey"
                @keyup="suggestions.refresh()"
                @click="suggestions.refresh()"
                @select="onPromptSelect"
                @blur="suggestions.onBlur()"
                @focus="suggestions.onFocus()"
                @paste="onPaste"
              />
              <SuggestionMenu
                v-if="suggestions.isOpen.value && suggestions.kind.value"
                :id="suggestions.menuId"
                :items="suggestions.items.value"
                :active="suggestions.active.value"
                :status="suggestions.status.value"
                :error="suggestions.error.value"
                :kind="suggestions.kind.value"
                :option-id="suggestions.optionId"
                :placement="menuPlacement"
                :anchor="menuAnchor"
                @choose="(i) => suggestions.choose(i, 'click')"
                @hover="(i) => (suggestions.active.value = i)"
              />
            </div>
            <div
              data-test="nc-toolbar"
              class="flex flex-wrap items-center gap-0.5 px-2 pt-1.5 pb-2 [&_[aria-haspopup=menu]]:h-9 pointer-coarse:[&_[aria-haspopup=menu]]:h-11 [&_[aria-haspopup=menu]:not(.text-warning-soft)]:border-transparent [&_[aria-haspopup=menu]:not(.text-warning-soft):hover]:bg-card"
            >
              <input ref="fileInput" type="file" data-test="nc-file-input" :accept="IMAGE_TYPES.join(',')" multiple tabindex="-1" class="hidden" @change="onPick" />
              <button type="button" data-test="nc-attach" aria-label="Anexar imagem" title="Anexar imagem" class="flex size-9 cursor-pointer items-center justify-center rounded-lg pointer-coarse:size-11 border-none bg-transparent text-fg-muted hover:bg-elevated hover:text-fg focus-visible:outline-2 focus-visible:outline-primary" @click="fileInput?.click()">
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 12.5l-8.6 8.6a5 5 0 0 1-7.1-7.1l9-9a3.3 3.3 0 0 1 4.7 4.7l-9 9a1.7 1.7 0 0 1-2.4-2.4l8.3-8.3" /></svg>
              </button>
              <button
                v-if="dictation.supported"
                type="button"
                data-test="nc-dictate"
                :aria-label="dictation.recording.value ? 'Parar ditado' : 'Ditar mensagem'"
                :aria-pressed="dictation.recording.value"
                :title="dictation.recording.value ? 'Parar ditado' : 'Ditar mensagem'"
                class="flex size-9 cursor-pointer items-center justify-center rounded-lg pointer-coarse:size-11 border-none focus-visible:outline-2 focus-visible:outline-primary"
                :class="dictation.recording.value ? 'bg-diff-del-bg text-diff-del-fg' : 'bg-transparent text-fg-muted hover:bg-elevated hover:text-fg'"
                @click="dictation.toggle"
              >
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="9" y="3" width="6" height="11" rx="3" /><path d="M5 11a7 7 0 0 0 14 0M12 18v3" /></svg>
              </button>
              <span class="mx-1.5 h-4 w-px bg-line-strong" aria-hidden="true" />
              <OptionMenu data-codex-control="model" name="Modelo" :text="modelText" :options="modelOptions" :selected="draft.model ?? INHERIT" @select="selectModel">
                <template v-if="provider === 'claude'" #footer><ClaudeCliFooter /></template>
                <template v-else-if="provider === 'codex'" #footer><CodexCliFooter /></template>
              </OptionMenu>
              <OptionMenu name="Raciocínio" :text="effortText" :options="effortOptions" :selected="draft.effort ?? 'default'" @select="(v) => (draft.effort = v === 'default' ? null : (v as Effort))" />
              <OptionMenu data-codex-control="permissions" name="Modo" :text="modeText" :options="modeOptions" :selected="draft.permissionMode ?? 'default-account'" :highlight="effectiveMode === 'bypassPermissions'" @select="selectMode" />
            </div>
          </div>
          <div v-if="images.length" class="flex flex-wrap gap-2">
            <div v-for="image in images" :key="image.id" data-test="attachment-draft" class="flex items-center gap-2.5 rounded-lg border border-line-strong bg-card p-1.5">
              <img :src="image.url" alt="" class="size-11 rounded-md bg-line object-cover" />
              <div class="flex min-w-0 flex-col">
                <span class="max-w-40 truncate text-[0.8125rem] font-medium">{{ image.name }}</span>
                <span class="text-xs text-fg-muted">{{ formatSize(image.size) }}</span>
              </div>
              <button type="button" :aria-label="`Remover imagem ${image.name}`" class="flex size-11 cursor-pointer items-center justify-center rounded-md border-none bg-transparent text-fg-muted hover:bg-elevated hover:text-fg" @click="removeImage(image.id)">
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><line x1="6" y1="6" x2="18" y2="18" /><line x1="18" y1="6" x2="6" y2="18" /></svg>
              </button>
            </div>
          </div>
          <p v-if="images.length" data-test="nc-images-note" class="m-0 text-[0.8125rem] text-fg-muted">As imagens não ficam guardadas no rascunho: se você fechar esta janela, elas se perdem.</p>
          <span v-if="dictation.recording.value" data-test="nc-recording" role="status" class="flex items-center gap-1.5 text-sm text-diff-del-fg">
            <span class="size-2 animate-pulse rounded-full bg-diff-del-fg motion-reduce:animate-none" aria-hidden="true" />Gravando… clique no microfone para parar
          </span>
          <p v-else-if="dictation.error.value" role="alert" class="m-0 text-sm text-diff-del-fg">{{ dictation.error.value }}</p>
          <ul v-if="showExamples" data-test="nc-examples" aria-label="Sugestões para começar" class="m-0 flex list-none flex-wrap gap-2 p-0">
            <li v-for="example in REQUEST_EXAMPLES" :key="example.title">
              <button type="button" data-test="nc-example" :title="example.text" class="h-8 cursor-pointer rounded-full border border-line-strong bg-transparent px-3 text-[0.8125rem] text-fg-muted hover:bg-card hover:text-fg focus-visible:outline-2 focus-visible:outline-primary pointer-coarse:h-11" @click="useExample(example.text)">{{ example.title }}</button>
            </li>
          </ul>

          <div class="grid grid-cols-2 gap-3 sm:flex sm:flex-wrap sm:items-end">
            <div class="flex min-w-0 flex-col gap-1">
              <label for="nc-project" class="text-[0.8125rem] text-fg-muted">Projeto</label>
              <span :class="PICK">
                <ProjectMark :project-id="draft.projectId" :size="20" />
                <select id="nc-project" v-model.number="draft.projectId" data-test="nc-project" :disabled="createdId !== null" :title="createdId !== null ? 'A conversa já foi criada neste projeto.' : undefined" :class="SELECT" @change="draft.groupId = null">
                  <option v-for="p in available" :key="p.id" :value="p.id">{{ p.name }}</option>
                </select>
              </span>
            </div>
            <div v-if="providerOptions.length > 1" class="flex min-w-0 flex-col gap-1">
              <label for="nc-provider" class="text-[0.8125rem] text-fg-muted">Agente</label>
              <span :class="PICK">
                <KindMark :identity="agentIdentity(provider)" :size="20" />
                <select id="nc-provider" :value="provider" data-test="nc-provider" :disabled="createdId !== null || submitting" :class="SELECT" @change="selectProvider(($event.target as HTMLSelectElement).value as AgentProvider)">
                  <option v-for="id in providerOptions" :key="id" :value="id">{{ PROVIDER_NAMES[id] }}</option>
                </select>
              </span>
            </div>
            <span v-else data-test="nc-agent" class="flex h-10 items-center gap-2 px-1 text-sm text-fg"><KindMark :identity="agentIdentity(provider)" :size="20" />{{ agentIdentity(provider).name }}</span>
            <span v-if="branch" class="flex min-w-0 flex-col gap-1 max-sm:col-span-2 max-sm:flex-row max-sm:items-center max-sm:gap-2">
              <span class="text-[0.8125rem] text-fg-muted">Branch</span>
              <span data-test="nc-branch" :title="`Branch: ${branch}`" class="max-w-48 truncate font-mono text-xs text-fg sm:flex sm:h-10 sm:items-center">{{ branch }}</span>
            </span>
          </div>

          <div class="flex flex-col gap-3">
            <button type="button" data-test="nc-more" :aria-expanded="moreOpen" aria-controls="nc-more-options" class="-ml-1 flex h-8 w-fit cursor-pointer items-center gap-1 rounded-md px-1 text-sm text-fg-muted hover:text-fg focus-visible:outline-2 focus-visible:outline-primary pointer-coarse:h-11" @click="moreOpen = !moreOpen"><IconChevron :size="14" :open="moreOpen" />Mais opções</button>
            <div v-show="moreOpen" id="nc-more-options" class="grid gap-3 sm:grid-cols-2">
              <div class="flex min-w-0 flex-col gap-1.5">
                <label for="nc-title" class="text-sm font-medium text-fg">Título</label>
                <input id="nc-title" v-model="draft.title" data-test="nc-title" placeholder="Sem título, o primeiro pedido dá o nome" aria-label="Título (opcional)" maxlength="200" class="field h-10 text-sm" />
              </div>
              <div v-if="projectGroups.length" class="flex min-w-0 flex-col gap-1.5">
                <label for="nc-group" class="text-sm font-medium text-fg">Agrupador</label>
                <select id="nc-group" v-model="draft.groupId" data-test="nc-group" :disabled="createdId !== null" class="field h-10 cursor-pointer text-sm pointer-coarse:h-11">
                  <option :value="null">Nenhum</option>
                  <option v-for="g in projectGroups" :key="g.id" :value="g.id">{{ groupOptionLabel(g, draft.projectId!, projects.projects) }}</option>
                </select>
              </div>
            </div>
          </div>
          <p v-if="error" data-test="nc-error" role="alert" class="m-0 text-sm text-diff-del-fg">{{ error }}</p>
        </div>
        <footer class="flex shrink-0 flex-wrap items-center gap-x-2 gap-y-2 border-t border-line px-4 py-3 sm:px-5">
          <span class="text-[0.8125rem] text-fg-muted max-sm:grow">Ao fechar, o rascunho fica guardado.</span>
          <button type="button" data-test="nc-discard" aria-label="Descartar rascunho" :disabled="submitting" :class="BTN_QUIET" @click="discard">Descartar</button>
          <span class="grow max-sm:hidden" />
          <span data-test="nc-hint" title="Ctrl+Enter quebra a linha" class="pr-1 text-[0.8125rem] text-fg-subtle max-sm:hidden pointer-coarse:hidden">Enter envia</span>
          <button type="button" data-test="nc-submit" :class="BTN_PRIMARY" class="max-sm:h-11 max-sm:w-full" :disabled="!canSubmit" @click="submit">{{ submitting ? 'Iniciando…' : 'Iniciar conversa' }}</button>
        </footer>
      </template>
    </div>
    <BypassConfirmDialog v-if="confirmingBypass" :provider-name="provider === 'codex' ? PROVIDER_NAMES.codex : undefined" @cancel="confirmingBypass = false" @confirm="confirmBypass" />
  </div>
</template>
