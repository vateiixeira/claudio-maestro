<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { errorMessage, interruptSession, sendMessage } from '../../api/http'
import { loadDraftImages, loadDraftText, onDraftPushed, saveDraftImages, saveDraftText } from '../../conversation/composerDrafts'
import { useDictation } from '../../conversation/dictation'
import { type DraftImage, attachImages, base64Of, filesFrom, formatSize } from '../../conversation/images'
import { type PendingDraft, onPendingDraft, takePendingDraft } from '../../conversation/pendingDrafts'
import { formatTerminalAttachments } from '../../conversation/terminalText'
import { useComposerSuggestions } from '../../conversation/useComposerSuggestions'
import { rememberSentImages } from '../../conversation/localImages'
import { useConversationStore } from '../../stores/conversation'
import { useNewConversationStore } from '../../stores/newConversation'
import { useSessionsStore } from '../../stores/sessions'
import { useTerminalStore } from '../../stores/terminal'
import type { SessionState } from '../../types/api'
import IconPendulum from '../icons/IconPendulum.vue'
import MentionMirror from './MentionMirror.vue'
import SuggestionMenu from './SuggestionMenu.vue'

// `blockedReason`: why sending is not possible now (e.g. the project folder is gone).
const props = defineProps<{ sessionId: string; state: SessionState; blockedReason?: string | null; compactOnMobile?: boolean }>()
// `sending`: the user just sent a message from here, so the conversation can follow it to the end.
const emit = defineEmits<{ sending: [] }>()

const mobileOptionsOpen = ref(false)
const pendingDraft = takePendingDraft(props.sessionId)
const text = ref(loadDraftText(props.sessionId))
const sending = ref(false)
const interrupting = ref(false)
const error = ref<string | null>(pendingDraft?.error ?? null)
const textarea = ref<HTMLTextAreaElement | null>(null)

const images = ref<DraftImage[]>(loadDraftImages(props.sessionId))

function restorePendingDraft(draft: PendingDraft) {
  error.value = draft.error
  // Keep anything composed while the first request was pending, including while away.
  if (text.value === '' && images.value.length === 0) {
    text.value = draft.text
    images.value = draft.images ?? []
    void nextTick(resize)
  }
}
if (pendingDraft) restorePendingDraft(pendingDraft)
// The draft follows every change (typing, dictation, send), so switching sessions loses nothing.
watch(text, (value) => saveDraftText(props.sessionId, value), { immediate: true })
// Deep: attaching an image pushes into the same array.
watch(images, (list) => saveDraftImages(props.sessionId, list), { immediate: true, deep: true })

// Pieces of terminal output the user attached to the next message. They live in the store, so they survive switching sessions.
const terminal = useTerminalStore()
const snippets = computed(() => terminal.attachments[props.sessionId] ?? [])
const SNIPPET_PREVIEW = 60

/** The first line of a snippet for its chip, cut at 60 characters. */
function snippetPreview(snippet: string): string {
  const first = snippet.split(/\r\n?|\n/).find((line) => line.trim() !== '') ?? ''
  return first.length > SNIPPET_PREVIEW ? `${first.slice(0, SNIPPET_PREVIEW)}…` : first
}

const canSend = computed(
  () => !sending.value && !props.blockedReason && (text.value.trim() !== '' || images.value.length > 0 || snippets.value.length > 0),
)

/** Attaches image files after checking format, size and count. Used by paste and drop. */
async function addFiles(files: File[]) {
  const { error: problem } = await attachImages(() => images.value, files)
  error.value = problem
}
defineExpose({ addFiles })

function removeImage(id: number) {
  images.value = images.value.filter((i) => i.id !== id)
}

function onPaste(event: ClipboardEvent) {
  const files = filesFrom(event.clipboardData)
  if (!files.length) return
  event.preventDefault()
  void addFiles(files)
}

function onDrop(event: DragEvent) {
  const files = filesFrom(event.dataTransfer)
  if (!files.length) return
  event.preventDefault()
  event.stopPropagation()
  void addFiles(files)
}

const sessions = useSessionsStore()
const controls = ref<HTMLElement | null>(null)
const newConversation = useNewConversationStore()
const suggestions = useComposerSuggestions({
  controls,
  revealControls: () => { mobileOptionsOpen.value = true },
  newConversation: () => {
    const session = sessions.find(props.sessionId)
    if (session) newConversation.open(session.project_id, session.group_id, 'codex')
  },
  textarea,
  text,
  scope: () => ({ sessionId: props.sessionId }),
  provider: () => sessions.find(props.sessionId)?.provider,
  onApplied: resize,
})

const dictation = useDictation({
  begin() {
    suggestions.close()
    const el = textarea.value
    return { text: text.value, cursor: el?.selectionStart ?? text.value.length }
  },
  update(value, cursor) {
    text.value = value
    const el = textarea.value
    if (el) {
      el.value = value
      el.setSelectionRange(cursor, cursor)
    }
    nextTick(resize)
  },
})

// The highlight layer behind the field follows its scroll.
const scrollTop = ref(0)
function onScroll() {
  scrollTop.value = textarea.value?.scrollTop ?? 0
}

// A draft pushed from outside (a button that leaves the start of a sentence in the chat) replaces the text and puts the cursor at its end.
function takePushedDraft(value: string) {
  text.value = value
  void nextTick(() => {
    resize()
    const el = textarea.value
    el?.focus()
    el?.setSelectionRange(value.length, value.length)
  })
}

let stopPendingDraft = () => {}
let stopPushedDraft = () => {}
onMounted(() => {
  stopPendingDraft = onPendingDraft(props.sessionId, restorePendingDraft)
  stopPushedDraft = onDraftPushed(props.sessionId, takePushedDraft)
  void nextTick(resize)
})
onBeforeUnmount(() => {
  stopPendingDraft()
  stopPushedDraft()
})

const busy = computed(() => props.state === 'running' || props.state === 'awaiting_decision')

// Grows with the text up to 40% of the column, then scrolls.
function resize() {
  const el = textarea.value
  if (!el) return
  const column = el.closest('section') as HTMLElement | null
  const max = (column?.clientHeight || window.innerHeight) * 0.4
  el.style.height = 'auto'
  el.style.height = `${Math.min(el.scrollHeight, max)}px`
  el.style.overflowY = el.scrollHeight > max ? 'auto' : 'hidden'
}

// Typing while dictating stops the dictation, so it does not overwrite what was typed.
function onInput() {
  if (dictation.recording.value) dictation.stop()
  resize()
  suggestions.refresh()
}

// setSelectionRange (used by the dictation to place the cursor) fires `select`, so the
// event is ignored while recording: dictated text must never open the menus.
function onSelect() {
  if (dictation.recording.value) return
  suggestions.refresh()
}

function insertNewline() {
  const el = textarea.value
  if (!el) return
  const start = el.selectionStart ?? text.value.length
  const end = el.selectionEnd ?? start
  text.value = text.value.slice(0, start) + '\n' + text.value.slice(end)
  el.value = text.value
  el.setSelectionRange(start + 1, start + 1)
  nextTick(resize)
}

function onKeydown(event: KeyboardEvent) {
  if (suggestions.onKeydown(event)) return
  if (event.key !== 'Enter' || event.isComposing || event.keyCode === 229) return
  if (event.shiftKey) return // browser inserts the line break
  event.preventDefault()
  if (event.ctrlKey || event.metaKey || event.altKey) insertNewline()
  else void send()
}

async function send() {
  const message = text.value
  // A copy: an image that finishes reading while the request is out is not part of this message.
  const attached = [...images.value]
  const sentSnippets = [...snippets.value]
  if (!canSend.value || suggestions.runLocalCommand()) return
  suggestions.close()
  if (attached.length || sentSnippets.length) {
    error.value = suggestions.attachmentError()
    if (error.value) return
  }
  if (dictation.recording.value) dictation.stop()
  sending.value = true
  error.value = null
  emit('sending')
  // Registered before the request: the user item may arrive over the socket first.
  const forget = attached.length ? rememberSentImages(props.sessionId, attached.map((i) => ({ url: i.url, mediaType: i.mediaType, size: i.size }))) : () => {}
  try {
    const result = await sendMessage(
      props.sessionId,
      formatTerminalAttachments(sentSnippets, message),
      attached.map((i) => ({ media_type: i.mediaType, data: base64Of(i) })),
    )
    if (result?.queued) forget()
    if (result?.external_activity) useConversationStore().noteExternalActivity(props.sessionId)
    // Only clear if the user did not keep typing meanwhile.
    if (text.value === message) text.value = ''
    images.value = images.value.filter((i) => !attached.includes(i))
    // Only what was sent: a snippet attached while the request was out stays for the next message.
    if (snippets.value.length === sentSnippets.length) terminal.takeAttachments(props.sessionId)
    else for (let i = 0; i < sentSnippets.length; i++) terminal.removeAttachment(props.sessionId, 0)
    // Explicit: the watchers stop when the user left this session before the reply came back.
    saveDraftText(props.sessionId, text.value)
    saveDraftImages(props.sessionId, images.value)
    nextTick(resize)
  } catch (e) {
    forget()
    error.value = errorMessage(e)
  } finally {
    sending.value = false
  }
}

async function interrupt() {
  interrupting.value = true
  error.value = null
  try {
    await interruptSession(props.sessionId)
  } catch (e) {
    error.value = errorMessage(e)
  } finally {
    interrupting.value = false
  }
}
</script>

<template>
  <div class="flex flex-col gap-2.5" :class="{ 'compact-mobile-composer': compactOnMobile }" @dragover.prevent @drop="onDrop">
    <p v-if="blockedReason" :id="`blocked-${sessionId}`" class="m-0 text-sm text-fg-muted">{{ blockedReason }}</p>
    <p v-if="error" role="alert" class="m-0 text-sm text-diff-del-fg">{{ error }}</p>
    <p v-else-if="dictation.error.value" role="alert" class="m-0 text-sm text-diff-del-fg">{{ dictation.error.value }}</p>
    <div v-if="images.length || snippets.length" class="flex flex-wrap gap-2">
      <div
        v-for="(snippet, index) in snippets"
        :key="`terminal-${index}`"
        data-test="terminal-attachment"
        class="flex items-center gap-2.5 rounded-lg border border-line-strong bg-card p-1.5 pl-3"
      >
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="shrink-0 text-type-command" aria-hidden="true"><polyline points="4 17 10 11 4 5" /><line x1="12" y1="19" x2="20" y2="19" /></svg>
        <div class="flex min-w-0 flex-col">
          <span class="text-[0.8125rem] font-medium">Trecho do terminal</span>
          <span class="max-w-64 truncate font-mono text-xs text-fg-subtle">{{ snippetPreview(snippet) }}</span>
        </div>
        <button
          type="button"
          aria-label="Remover trecho do terminal"
          class="flex size-11 cursor-pointer items-center justify-center rounded-md border-none bg-transparent text-fg-muted hover:bg-elevated hover:text-fg"
          @click="terminal.removeAttachment(sessionId, index)"
        >
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><line x1="6" y1="6" x2="18" y2="18" /><line x1="18" y1="6" x2="6" y2="18" /></svg>
        </button>
      </div>
      <div
        v-for="image in images"
        :key="image.id"
        data-test="attachment-draft"
        class="flex items-center gap-2.5 rounded-lg border border-line-strong bg-card p-1.5"
      >
        <img :src="image.url" alt="" class="size-11 rounded-md bg-line object-cover" />
        <div class="flex min-w-0 flex-col">
          <span class="max-w-40 truncate text-[0.8125rem] font-medium">{{ image.name }}</span>
          <span class="text-xs text-fg-subtle">{{ formatSize(image.size) }}</span>
        </div>
        <button
          type="button"
          :aria-label="`Remover imagem ${image.name}`"
          class="flex size-11 cursor-pointer items-center justify-center rounded-md border-none bg-transparent text-fg-muted hover:bg-elevated hover:text-fg"
          @click="removeImage(image.id)"
        >
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><line x1="6" y1="6" x2="18" y2="18" /><line x1="18" y1="6" x2="6" y2="18" /></svg>
        </button>
      </div>
    </div>
    <div
      data-test="composer-frame"
      class="rounded-2xl border border-line-strong bg-panel focus-within:border-fg-muted"
    >
      <div v-if="busy || state === 'connecting'" data-test="composer-working" class="flex min-h-14 items-center gap-3 border-b border-line py-2 pr-2 pl-3.5">
        <slot name="working"><IconPendulum :size="16" class="text-ok" /><span class="grow text-sm text-fg-muted">Trabalhando</span></slot>
        <button
          v-if="busy"
          type="button"
          data-test="interrupt"
          class="flex h-9 shrink-0 cursor-pointer items-center gap-2 rounded-lg border border-line-strong bg-transparent px-3.5 text-sm font-semibold text-fg hover:bg-card focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary disabled:opacity-60 pointer-coarse:h-11"
          :disabled="interrupting"
          @click="interrupt"
        >
          <svg width="12" height="12" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><rect x="4" y="4" width="16" height="16" rx="2" /></svg>
          {{ interrupting ? 'Parando…' : 'Parar' }}
        </button>
      </div>
      <slot name="top" />
      <label :for="`msg-${sessionId}`" class="sr-only">Mensagem</label>
      <div class="relative min-w-0">
        <MentionMirror
          :text="text"
          :mentions="suggestions.mentions.value"
          :hint="suggestions.argumentHint.value"
          :scroll-top="scrollTop"
          class="px-3.5 py-[14px] font-sans text-[0.9375rem] leading-normal"
        />
        <textarea
          :id="`msg-${sessionId}`"
          ref="textarea"
          v-model="text"
          rows="1"
          :placeholder="busy ? 'Escreva o próximo pedido' : 'Escreva o que você precisa'"
          title="Ctrl+V cola imagens, Shift+Enter quebra a linha"
          role="combobox"
          aria-autocomplete="list"
          :aria-expanded="suggestions.isOpen.value"
          :aria-controls="suggestions.menuId"
          :aria-activedescendant="suggestions.isOpen.value && suggestions.items.value.length ? suggestions.optionId(suggestions.active.value) : undefined"
          class="relative block min-h-[49px] w-full resize-none overflow-hidden border-none bg-transparent px-3.5 py-[14px] font-sans text-[0.9375rem] leading-normal text-fg outline-none"
          @input="onInput"
          @scroll="onScroll"
          @keydown="onKeydown"
          @keyup="suggestions.refresh()"
          @click="suggestions.refresh()"
          @select="onSelect"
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
          @choose="(i) => suggestions.choose(i, 'click')"
          @hover="(i) => (suggestions.active.value = i)"
        />
      </div>
      <div
        data-test="composer-toolbar"
        class="flex flex-wrap items-center gap-1 px-2 pt-1.5 pb-2 [&_[aria-haspopup=menu]]:h-8 [&_[aria-haspopup=menu]:not(.bg-elevated)]:border-transparent [&_[aria-haspopup=menu]:not(.bg-elevated):hover]:bg-card pointer-coarse:[&_[aria-haspopup=menu]]:h-11"
      >
        <button v-if="compactOnMobile" type="button" data-test="composer-options-toggle" class="composer-options-toggle" :aria-expanded="mobileOptionsOpen" :aria-controls="`composer-options-${sessionId}`" @click="mobileOptionsOpen = !mobileOptionsOpen">{{ mobileOptionsOpen ? 'Fechar opções da conversa' : 'Opções da conversa' }}</button>
        <div ref="controls" :id="`composer-options-${sessionId}`" data-test="composer-options" class="composer-options flex min-w-0 grow basis-48 flex-wrap items-center gap-0.5 max-sm:contents" :class="{ 'mobile-expanded': mobileOptionsOpen }">
          <slot name="controls" />
        </div>
        <!-- Dictate and send stay together. On a phone the options flow in the same lines as them (`contents`), so none is cut: the ones
             that do not fit go to a second line, with these two at its end. -->
        <div data-test="composer-actions" class="ml-auto flex shrink-0 items-center gap-1">
          <button
            v-if="dictation.supported"
            type="button"
            data-test="dictate"
            :aria-label="dictation.recording.value ? 'Parar ditado' : 'Ditar mensagem'"
            :aria-pressed="dictation.recording.value"
            :title="dictation.recording.value ? 'Parar ditado' : 'Ditar mensagem'"
            class="flex size-9 shrink-0 cursor-pointer items-center justify-center rounded-lg border-none pointer-coarse:size-11 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
            :class="dictation.recording.value ? 'bg-diff-del-bg text-diff-del-fg' : 'bg-transparent text-fg-muted hover:bg-elevated hover:text-fg'"
            @click="dictation.toggle"
          >
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="9" y="3" width="6" height="11" rx="3" /><path d="M5 11a7 7 0 0 0 14 0M12 18v3" /></svg>
          </button>
          <button
            type="button"
            data-test="send"
            class="h-9 shrink-0 cursor-pointer rounded-lg border-none bg-primary px-4 pointer-coarse:h-11 text-sm font-semibold text-primary-fg focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary disabled:cursor-default disabled:bg-elevated disabled:text-fg-subtle"
            :disabled="!canSend"
            :title="blockedReason || undefined"
            :aria-describedby="blockedReason ? `blocked-${sessionId}` : undefined"
            @click="send"
          >
            Enviar
          </button>
        </div>
      </div>
    </div>
    <span v-if="dictation.recording.value" data-test="recording" role="status" class="flex items-center gap-1.5 text-xs text-diff-del-fg">
      <span class="size-2 animate-pulse rounded-full bg-diff-del-fg" aria-hidden="true" />Gravando. Clique no microfone para parar
    </span>
  </div>
</template>

<style scoped>
.composer-options-toggle{display:none}
@media(max-width:600px),(max-height:760px){
.compact-mobile-composer .composer-options-toggle{display:block;align-self:flex-start;min-height:28px;padding:2px 0;border:0;background:transparent;color:var(--color-fg-muted);font:inherit;font-size:0.75rem;cursor:pointer}
.compact-mobile-composer .composer-options-toggle:focus-visible{outline:2px solid var(--color-primary);outline-offset:2px}
.compact-mobile-composer .composer-options:not(.mobile-expanded){display:none}
.compact-mobile-composer .composer-options.mobile-expanded{flex-basis:100%;max-height:96px;overflow-y:auto}
}
</style>
