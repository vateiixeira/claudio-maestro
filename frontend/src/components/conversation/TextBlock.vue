<script setup lang="ts">
import { computed, inject, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { fetchArtifact } from '../../api/http'
import { artifactImageType } from '../../conversation/artifacts'
import { onCodeCopyClick } from '../../conversation/codeCopy'
import { applyRunStates, onCodeRunClick } from '../../conversation/codeRun'
import { renderMarkdown } from '../../conversation/markdown'
import { useSmoothText } from '../../conversation/useSmoothText'
import { MESSAGE_FOCUS_KEY } from '../../conversation/find'
import { SESSION_ID_KEY } from '../../stores/changesPanel'
import { useTerminalStore } from '../../stores/terminal'
import { NOTHING_TO_REPORT } from '../../bots/textsChat'
import type { TextItem } from '../../types/conversation'

// The reply is running text over the background, with no box: only the work has a frame.
const props = defineProps<{ item: TextItem }>()
// Tells the conversation that the text on screen grew, so it can keep the end in view.
const emit = defineEmits<{ reveal: [] }>()

// Safe: markdown-it runs with `html: false`, so raw HTML in the text is escaped.
// While the reply streams, the markdown comes from the paced text (one render per frame at most);
// the copy button still uses the whole text that arrived.
const shown = useSmoothText(() => props.item.text, () => props.item.streaming)
// Paths to .md files in the text link to the reader page of this conversation (none outside a column).
const sessionId = inject(SESSION_ID_KEY, null)
// The search took the user here: the block is marked for a moment.
const messageFocus = inject(MESSAGE_FOCUS_KEY, ref<string | null>(null))
const highlighted = computed(() => messageFocus.value === props.item.id)
// Shell blocks get a play button, but not while the reply is still being written (the last block may be cut).
const runnable = computed(() => !!sessionId?.value && !props.item.streaming)
const html = computed(() => renderMarkdown(shown.value, {
  sessionId: sessionId?.value, runnable: runnable.value, inlineArtifacts: true,
}))
// Only a reply in a conversation can run commands; the store is not needed (nor Pinia) without one.
const terminal = sessionId ? useTerminalStore() : null
const body = ref<HTMLElement | null>(null)
// A bot's turn that ended in the "nothing to report" marker, with nothing before it: a neutral line instead of an empty block.
const nothingToReport = computed(() => props.item.quiet === true && !props.item.text.trim())

// `v-html` redoes the blocks whenever the text changes, so the run states are put back after each render.
function showRunStates() {
  if (terminal && body.value) applyRunStates(body.value, props.item.id, terminal.runs)
}
onMounted(showRunStates)
watch([html, () => terminal?.runs], showRunStates, { flush: 'post' })

// Images in v-html need the authenticated fetch. The link still opens the viewer if loading fails.
watch([html, body, () => props.item.streaming], ([, container, streaming], _previous, onCleanup) => {
  if (!container || streaming) return
  const images = container.querySelectorAll<HTMLImageElement>('img[data-artifact-image]')
  if (!images.length) return
  const abort = new AbortController()
  const urls = new Map<string, Promise<string>>()
  onCleanup(() => {
    abort.abort()
    for (const url of urls.values()) void url.then((value) => URL.revokeObjectURL(value), () => {})
  })
  for (const image of images) {
    const name = image.dataset.artifactImage ?? ''
    const type = artifactImageType(name)
    if (!type) continue
    let url = urls.get(name)
    if (!url) {
      url = fetchArtifact(name, abort.signal).then((blob) => URL.createObjectURL(blob.slice(0, blob.size, type)))
      urls.set(name, url)
    }
    void url.then((value) => {
      if (!abort.signal.aborted) image.src = value
    }, () => {})
  }
}, { flush: 'post' })

function onBodyClick(event: MouseEvent) {
  void onCodeCopyClick(event)
  if (!terminal || !sessionId?.value) return
  const id = sessionId.value
  onCodeRunClick(event, props.item.id, (command, blockKey) => void terminal.run(id, command, blockKey))
}
// After the DOM has the new text; nothing is said at mount, history appears whole.
watch(shown, () => emit('reveal'), { flush: 'post' })

const status = ref('')
let timer: ReturnType<typeof setTimeout> | undefined

async function copy() {
  try {
    await navigator.clipboard.writeText(props.item.text)
    status.value = 'Copiado'
  } catch {
    status.value = 'Não foi possível copiar'
  }
  clearTimeout(timer)
  timer = setTimeout(() => { status.value = '' }, 1500)
}
onBeforeUnmount(() => clearTimeout(timer))
</script>

<template>
  <p v-if="nothingToReport" data-test="nothing-to-report" :data-item-id="item.id" class="m-0 text-[0.84375rem] leading-[1.6] text-fg-subtle">{{ NOTHING_TO_REPORT }}</p>
  <div
    v-else
    :data-item-id="item.id"
    tabindex="-1"
    :data-highlighted="highlighted ? 'true' : undefined"
    class="group/text relative rounded-lg outline-none"
    :class="highlighted ? 'ring-2 ring-primary' : ''"
  >
    <div class="markdown answer text-[0.9375rem] leading-[1.65]">
      <div ref="body" @click="onBodyClick" v-html="html" />
      <span
        v-if="item.streaming"
        data-test="streaming"
        class="ml-0.5 inline-block h-4 w-1.5 animate-pulse rounded-sm bg-fg-muted align-text-bottom"
        aria-label="Escrevendo"
      />
    </div>
    <!-- With a pointer it floats over the corner, so the steps stay close to one another; on touch it has its own line. -->
    <div v-if="!item.streaming" data-test="copy-line" class="-mt-1 -mb-2.5 flex items-center gap-2 text-xs [@media(hover:hover)]:absolute [@media(hover:hover)]:-top-1.5 [@media(hover:hover)]:right-0 [@media(hover:hover)]:my-0 [@media(hover:hover)]:flex-row-reverse">
      <button
        type="button"
        data-test="copy"
        aria-label="Copiar resposta"
        class="inline-flex h-8 cursor-pointer items-center gap-1.5 rounded-lg bg-card px-2.5 text-xs text-fg-muted [@media(hover:none)]:h-11 [@media(hover:none)]:bg-transparent [@media(hover:none)]:px-0 opacity-0 pointer-events-none transition-opacity hover:bg-elevated hover:text-fg focus-visible:opacity-100 focus-visible:pointer-events-auto focus-visible:outline-2 focus-visible:outline-primary group-hover/text:opacity-100 group-hover/text:pointer-events-auto group-focus-within/text:opacity-100 group-focus-within/text:pointer-events-auto [@media(hover:none)]:opacity-100 [@media(hover:none)]:pointer-events-auto"
        @click="copy"
      >
        <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <rect x="9" y="9" width="11" height="11" rx="2" />
          <path d="M5 15V6a2 2 0 0 1 2-2h9" />
        </svg>
        Copiar
      </button>
      <span data-test="copy-status" class="text-fg-subtle" aria-live="polite">{{ status }}</span>
    </div>
  </div>
</template>

<style scoped>
/* The words keep a line that is easy to read; code, tables and pictures take the width there is. */
.answer :deep(> div > :not(pre, table, .code-block, p:has(img))) { max-width: 72ch; }
</style>
