<script setup lang="ts">
import { computed, ref, watch, watchEffect } from 'vue'
import { useRoute } from 'vue-router'
import { ApiError, errorMessage, fetchArtifact, fetchSessionFile } from '../api/http'
import FileLocation from '../components/files/FileLocation.vue'
import { artifactHref, artifactImageType, artifactMediaType, validArtifactPath } from '../conversation/artifacts'
import { prepareHtmlPreview } from '../conversation/htmlPreview'
import { fileViewHref } from '../conversation/markdown'

const props = defineProps<{ id?: string }>()
const route = useRoute()
const scratchpad = computed(() => props.id && typeof route.query.rascunho === 'string' ? route.query.rascunho : '')
const path = computed(() => scratchpad.value || (props.id && typeof route.query.caminho === 'string' ? route.query.caminho : ''))
const artifact = computed(() => typeof route.query.nome === 'string' ? route.query.nome : '')
const line = computed(() => typeof route.query.linha === 'string' ? route.query.linha : undefined)
const shownPath = computed(() => props.id ? path.value : artifact.value)
const name = computed(() => shownPath.value.split('/').filter(Boolean).pop() ?? '')
const downloadUrl = ref('')
const imageUrl = ref('')
const media = ref<{ kind: 'video' | 'audio' | 'pdf'; url: string } | null>(null)
const mediaFailed = ref(false)
const page = ref<{ html: string; hasScripts: boolean; running: boolean } | null>(null)
const previewText = ref<string | null>(null)
const error = ref('')
/** The file is not where the path says: the project may know where it is. */
const missing = ref(false)
const copied = ref('')
const mark = ref<HTMLElement | null>(null)
const highlighted = computed(() => {
  const line = Number(route.query.linha)
  if (previewText.value === null || !Number.isSafeInteger(line) || line < 1) return null
  const lines = previewText.value.split('\n')
  if (line > lines.length) return null
  return {
    before: line > 1 ? `${lines.slice(0, line - 1).join('\n')}\n` : '',
    text: lines[line - 1],
    after: line < lines.length ? `\n${lines.slice(line).join('\n')}` : '',
  }
})
watch([mark, highlighted], () => mark.value?.scrollIntoView({ block: 'center' }), { flush: 'post' })

const isolatedPreviewExtensions = new Set(['html', 'htm', 'svg'])
const MAX_TEXT_BYTES = 1024 * 1024

async function textPreview(blob: Blob): Promise<string | null> {
  if (blob.size > MAX_TEXT_BYTES) return null
  const buffer = await blob.arrayBuffer()
  try {
    const text = new TextDecoder('utf-8', { fatal: true }).decode(buffer)
    return /[\u0000-\u0008\u000e-\u001f]/u.test(text) ? null : text
  } catch {
    return null
  }
}

// The preview can only show what the app gives it: a page (or its script, or a `<meta refresh>`) must not
// take the frame to another site, with what it has read in the address. This tab only holds the reader.
if (!document.head.querySelector('meta[data-preview-frames]')) {
  const policy = document.createElement('meta')
  policy.httpEquiv = 'Content-Security-Policy'
  policy.content = 'frame-src blob:'
  policy.dataset.previewFrames = ''
  document.head.append(policy)
}

watchEffect(() => { document.title = `${name.value || 'Arquivo'} - Cláudio Maestro` })

/** Prepares the page on screen again, with its scripts running or not. */
let preparePage: ((scripts: boolean) => Promise<void>) | null = null

watch([path, scratchpad, artifact, () => props.id], async ([requested, scratch, artifactPath, sessionId], _previous, onCleanup) => {
  const filename = name.value
  downloadUrl.value = ''
  imageUrl.value = ''
  media.value = null
  mediaFailed.value = false
  page.value = null
  preparePage = null
  previewText.value = null
  error.value = ''
  missing.value = false
  copied.value = ''
  if (sessionId ? !requested || !filename : !validArtifactPath(artifactPath)) {
    error.value = 'Nome de arquivo inválido.'
    return
  }

  const abort = new AbortController()
  const urls: string[] = []
  const objectUrl = (blob: Blob) => {
    const url = URL.createObjectURL(blob)
    urls.push(url)
    return url
  }
  onCleanup(() => {
    abort.abort()
    urls.forEach((url) => URL.revokeObjectURL(url))
  })
  try {
    const read = (file: string) => sessionId
      ? fetchSessionFile(sessionId, file, !!scratch, abort.signal)
      : fetchArtifact(file, abort.signal)
    const href = (file: string) =>
      window.location.origin + (sessionId ? fileViewHref(sessionId, file, null, !!scratch) : artifactHref(file))
    const source = sessionId ? requested : artifactPath
    const blob = await read(source)
    const extension = /\.([a-z0-9]+)$/i.exec(filename)?.[1]?.toLowerCase() ?? ''
    const imageType = artifactImageType(filename)
    const mediaType = extension === 'pdf' ? 'application/pdf' : artifactMediaType(filename)
    const typed = (type: string) => objectUrl(blob.slice(0, blob.size, type))
    // SVG can contain scripts, so it shares the isolated preview instead of getting an image blob URL.
    if (isolatedPreviewExtensions.has(extension)) {
      const html = await blob.text()
      preparePage = async (scripts) => {
        const prepared = await prepareHtmlPreview(html, { path: source, scripts, read, href })
        if (!abort.signal.aborted) page.value = { ...prepared, running: scripts }
      }
      await preparePage(false)
      if (abort.signal.aborted) return
    } else if (!imageType && !mediaType) {
      const text = await textPreview(blob)
      if (abort.signal.aborted) return
      previewText.value = text
    }
    if (imageType) imageUrl.value = typed(imageType)
    else if (mediaType) media.value = { kind: extension === 'pdf' ? 'pdf' : mediaType.startsWith('audio') ? 'audio' : 'video', url: typed(mediaType) }
    downloadUrl.value = objectUrl(blob)
  } catch (e) {
    if (abort.signal.aborted) return
    error.value = errorMessage(e)
    missing.value = !!sessionId && e instanceof ApiError && (e.status === 404 || e.status === 403)
  }
}, { immediate: true })

async function copyPath() {
  try {
    await navigator.clipboard.writeText(shownPath.value)
    copied.value = 'Caminho copiado'
  } catch {
    copied.value = 'Não foi possível copiar'
  }
}

const buttonClass = 'inline-flex min-h-8 shrink-0 cursor-pointer items-center rounded-md border border-line-strong bg-transparent px-3 text-[0.8125rem] font-medium text-fg hover:bg-elevated focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary pointer-coarse:min-h-11'
</script>

<template>
  <div class="flex h-full flex-col">
    <header class="flex flex-wrap items-center gap-x-3 gap-y-2 border-b border-line px-4 py-3 max-sm:gap-x-2">
      <div class="min-w-0 basis-0 grow max-sm:basis-full">
        <h1 class="m-0 truncate text-sm font-semibold">{{ name || 'Arquivo' }}</h1>
        <p v-if="shownPath.includes('/')" data-test="file-path" class="m-0 truncate font-mono text-xs text-fg-subtle" :title="shownPath">{{ shownPath }}</p>
      </div>
      <span role="status" class="text-xs text-fg-muted empty:hidden">{{ copied }}</span>
      <button
        v-if="page?.hasScripts"
        type="button"
        :class="buttonClass"
        :title="page.running ? undefined : 'Os scripts desta página estão parados. Rode só se você confia no arquivo: eles ficam isolados do Maestro e com os pedidos à internet bloqueados.'"
        @click="preparePage?.(!page.running)"
      >{{ page.running ? 'Parar scripts' : 'Rodar scripts' }}</button>
      <button v-if="id && path" type="button" :class="buttonClass" @click="copyPath">Copiar caminho</button>
      <a v-if="downloadUrl" :class="[buttonClass, 'no-underline']" :href="downloadUrl" :download="name">Baixar arquivo</a>
    </header>
    <!-- The popups are the links of the page, and without the escape the app would open in them without scripts.
         A sandbox only changes with a new frame, hence the key. -->
    <iframe
      v-if="page"
      :key="String(page.running)"
      class="min-h-0 w-full grow border-0"
      :title="name"
      :sandbox="`allow-popups allow-popups-to-escape-sandbox${page.running ? ' allow-scripts' : ''}`"
      referrerpolicy="no-referrer"
      :srcdoc="page.html"
    />
    <div v-else-if="imageUrl" class="min-h-0 grow overflow-auto">
      <img class="mx-auto max-w-none" :src="imageUrl" :alt="name" />
    </div>
    <iframe v-else-if="media?.kind === 'pdf'" class="min-h-0 w-full grow border-0" :title="name" :src="media.url" />
    <div v-else-if="media" class="flex min-h-0 grow flex-col items-center justify-center gap-3 p-4">
      <p v-if="mediaFailed" role="alert" class="text-fg-muted">O navegador não consegue reproduzir este arquivo. Baixe para abrir em outro programa.</p>
      <video v-else-if="media.kind === 'video'" controls class="max-h-full max-w-full" :src="media.url" :aria-label="name" @error="mediaFailed = true" />
      <audio v-else controls class="w-full max-w-xl" :src="media.url" :aria-label="name" @error="mediaFailed = true" />
    </div>
    <pre v-else-if="previewText !== null" class="min-h-0 grow overflow-auto px-4 py-4 text-sm leading-relaxed"><code><template v-if="highlighted">{{ highlighted.before }}<mark ref="mark" class="bg-primary/15 text-fg">{{ highlighted.text }}</mark>{{ highlighted.after }}</template><template v-else>{{ previewText }}</template></code></pre>
    <div v-else-if="missing" class="min-h-0 grow overflow-auto px-4 py-6">
      <div class="max-w-[80ch]">
        <FileLocation :session-id="id!" :path="path" :line="line" :scratchpad="!!scratchpad" :error="error" />
      </div>
    </div>
    <p v-else-if="error" role="alert" class="px-4 py-3 text-fg-muted">{{ error }}</p>
    <p v-else class="px-4 py-3 text-fg-muted" role="status">
      {{ downloadUrl ? 'Arquivo disponível para baixar.' : 'Carregando…' }}
    </p>
  </div>
</template>
