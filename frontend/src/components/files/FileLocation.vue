<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import { locateFile } from '../../api/http'
import { fileViewHref } from '../../conversation/markdown'
import type { FileLocation } from '../../types/api'

// What the readers show in place of a file that did not open: the file itself when the path was
// only incomplete, a choice when several match, the contents of a folder, or why it cannot open.
const props = defineProps<{
  sessionId: string
  path: string
  line?: string
  /** A temporary file of the conversation: it is nowhere else. */
  scratchpad?: boolean
  /** Why the file did not open. */
  error: string
}>()
const route = useRoute()
const router = useRouter()
const location = ref<FileLocation | null>(null)
const searching = ref(false)

watch(() => [props.sessionId, props.path, props.scratchpad] as const, async ([sessionId, path, scratchpad], _previous, onCleanup) => {
  location.value = null
  if (scratchpad) return
  const abort = new AbortController()
  onCleanup(() => abort.abort())
  searching.value = true
  try {
    const found = await locateFile(sessionId, path, abort.signal)
    if (abort.signal.aborted) return
    if (found.kind === 'missing' && found.total === 1) {
      const to = router.resolve(fileViewHref(sessionId, found.candidates[0]!.path, props.line))
      await router.replace({ path: to.path, query: to.query, hash: route.hash })
      return
    }
    location.value = found
  } catch {
    // The reason the file did not open is still shown.
  } finally {
    if (!abort.signal.aborted) searching.value = false
  }
}, { immediate: true })

const entries = computed(() => (location.value?.kind === 'directory' ? location.value.entries : location.value?.candidates) ?? [])
const reason = computed(() => {
  if (props.scratchpad) return 'Este arquivo era temporário e já foi apagado.'
  const found = location.value
  if (found?.kind === 'outside') return 'Este arquivo está fora dos projetos cadastrados, e o Maestro só lê arquivos dos projetos.'
  if (found?.kind === 'missing') return 'Não há nenhum arquivo com esse caminho no projeto. Ele pode ter sido apagado, renomeado ou estar em outra máquina.'
  if (found?.kind === 'directory') return 'Esta pasta está vazia.'
  return props.error
})
const heading = computed(() => location.value?.kind === 'directory'
  ? 'Conteúdo da pasta'
  : `Há ${location.value?.total} arquivos com esse caminho no projeto. Qual você quer abrir?`)
</script>

<template>
  <p v-if="searching" role="status" class="text-fg-muted">Procurando no projeto…</p>
  <section v-else-if="entries.length" data-test="file-location">
    <h2 class="m-0 text-lg font-semibold">{{ heading }}</h2>
    <p v-if="location!.total > entries.length" class="mt-1 text-sm text-fg-muted">Mostrando os {{ entries.length }} primeiros.</p>
    <ul class="m-0 mt-4 list-none divide-y divide-line border-y border-line p-0">
      <li v-for="entry in entries" :key="entry.path">
        <RouterLink
          :to="fileViewHref(sessionId, entry.path, location!.kind === 'directory' ? null : line)"
          class="flex min-h-10 items-center px-2 py-2 font-mono text-sm break-all text-fg no-underline hover:bg-card focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-primary pointer-coarse:min-h-11"
        >{{ entry.relative }}{{ entry.type === 'directory' ? '/' : '' }}</RouterLink>
      </li>
    </ul>
  </section>
  <div v-else role="alert" data-test="file-location-reason">
    <p class="m-0 text-lg font-semibold">{{ location?.kind === 'directory' ? 'Nada para mostrar.' : 'Não foi possível abrir o arquivo.' }}</p>
    <p class="mt-2 text-fg-muted">{{ reason }}</p>
    <p class="mt-2 font-mono text-xs break-all text-fg-subtle">{{ path }}</p>
  </div>
</template>
