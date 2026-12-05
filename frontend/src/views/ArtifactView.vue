<script setup lang="ts">
import { computed, ref, watch, watchEffect } from 'vue'
import { useRoute } from 'vue-router'
import { errorMessage, fetchArtifact, fetchSessionFile, openInSystem } from '../api/http'
import { artifactImageType, validArtifactPath } from '../conversation/artifacts'

const props = defineProps<{ id?: string }>()
const route = useRoute()
const scratchpad = computed(() => props.id && typeof route.query.rascunho === 'string' ? route.query.rascunho : '')
const path = computed(() => scratchpad.value || (props.id && typeof route.query.caminho === 'string' ? route.query.caminho : ''))
const artifact = computed(() => typeof route.query.nome === 'string' ? route.query.nome : '')
const name = computed(() => (props.id ? path.value : artifact.value).split('/').pop() ?? '')
const downloadUrl = ref('')
const previewUrl = ref('')
const previewHtml = ref('')
const previewText = ref<string | null>(null)
const error = ref('')
const actionError = ref('')
const canOpenSystem = computed(() => !!props.id && !scratchpad.value && path.value.startsWith('/'))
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

const previewPolicy = '<!doctype html><meta http-equiv="Content-Security-Policy" content="default-src \'none\'; img-src data:; style-src \'unsafe-inline\'; font-src data:; base-uri \'none\'">'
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

watchEffect(() => { document.title = `${name.value || 'Arquivo'} · Cláudio Maestro` })

async function openSystem(): Promise<void> {
  if (!canOpenSystem.value) return
  actionError.value = ''
  try {
    await openInSystem(path.value)
  } catch (e) {
    actionError.value = errorMessage(e)
  }
}

watch([path, scratchpad, artifact, () => props.id], async ([requested, scratch, artifactPath, sessionId], _previous, onCleanup) => {
  const filename = name.value
  downloadUrl.value = ''
  previewUrl.value = ''
  previewHtml.value = ''
  previewText.value = null
  error.value = ''
  if (sessionId ? !requested || !filename : !validArtifactPath(artifactPath)) {
    error.value = 'Nome de arquivo inválido.'
    return
  }

  const abort = new AbortController()
  onCleanup(() => {
    abort.abort()
    if (downloadUrl.value) URL.revokeObjectURL(downloadUrl.value)
    if (previewUrl.value) URL.revokeObjectURL(previewUrl.value)
  })
  try {
    const blob = sessionId
      ? await fetchSessionFile(sessionId, requested, !!scratch, abort.signal)
      : await fetchArtifact(artifactPath, abort.signal)
    const extension = /\.([a-z0-9]+)$/i.exec(filename)?.[1]?.toLowerCase() ?? ''
    const imageType = artifactImageType(filename)
    // SVG can contain scripts, so it shares the isolated preview instead of getting an image blob URL.
    const html = isolatedPreviewExtensions.has(extension) ? await blob.text() : null
    const text = html === null && !imageType && extension !== 'pdf' ? await textPreview(blob) : null
    if (abort.signal.aborted) return
    downloadUrl.value = URL.createObjectURL(blob)
    if (html !== null) previewHtml.value = previewPolicy + html
    else if (imageType) previewUrl.value = URL.createObjectURL(blob.slice(0, blob.size, imageType))
    else previewText.value = text
  } catch (e) {
    if (!abort.signal.aborted) error.value = errorMessage(e)
  }
}, { immediate: true })
</script>

<template>
  <div class="flex h-full flex-col">
    <header class="flex items-center justify-between gap-4 border-b border-line px-4 py-3">
      <h1 class="truncate text-sm font-semibold" :title="path || artifact">{{ name || 'Arquivo' }}</h1>
      <div class="flex shrink-0 items-center gap-2">
        <button
          v-if="downloadUrl && canOpenSystem"
          type="button"
          data-test="artifact-open-system"
          class="rounded-md border border-line-strong px-2.5 py-1 text-xs text-fg-muted hover:bg-card hover:text-fg focus-visible:outline-2 focus-visible:outline-primary"
          @click="openSystem"
        >Abrir no sistema</button>
        <a
          v-if="downloadUrl"
          class="rounded-md border border-line-strong px-2.5 py-1 text-xs text-fg-muted hover:bg-card hover:text-fg focus-visible:outline-2 focus-visible:outline-primary"
          :href="downloadUrl"
          :download="name"
        >Baixar arquivo</a>
      </div>
    </header>
    <p v-if="actionError" role="alert" class="m-0 border-b border-line px-4 py-2 text-xs text-diff-del-fg">{{ actionError }}</p>
    <iframe v-if="previewHtml" class="min-h-0 w-full grow border-0" :title="name" sandbox="" referrerpolicy="no-referrer" :srcdoc="previewHtml" />
    <div v-else-if="previewUrl" class="min-h-0 grow overflow-auto">
      <img class="mx-auto max-w-none" :src="previewUrl" :alt="name" />
    </div>
    <pre v-else-if="previewText !== null" class="min-h-0 grow overflow-auto px-4 py-4 text-sm leading-relaxed"><code><template v-if="highlighted">{{ highlighted.before }}<mark ref="mark" class="bg-primary/15 text-fg">{{ highlighted.text }}</mark>{{ highlighted.after }}</template><template v-else>{{ previewText }}</template></code></pre>
    <p v-else-if="error" role="alert" class="px-4 py-3 text-fg-muted">{{ error }}</p>
    <p v-else class="px-4 py-3 text-fg-muted" role="status">
      {{ downloadUrl ? 'Arquivo disponível para baixar.' : 'Carregando…' }}
    </p>
  </div>
</template>
