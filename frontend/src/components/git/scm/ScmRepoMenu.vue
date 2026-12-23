<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref, useId } from 'vue'
import { useMediaQuery } from '../../../useMediaQuery'
import { GIT_MENU, PHONE } from '../gitStyles'

defineProps<{
  merging: boolean
  canFetch: boolean
  canMerge: boolean
  /** Why Mesclar is off; shown under it. */
  mergeReason: string | null
  canRefresh: boolean
}>()
const emit = defineEmits<{ history: []; merge: []; fetch: []; refresh: []; abort: []; copy: []; close: [restoreFocus?: boolean] }>()
const panel = ref<HTMLElement | null>(null)
const reasonId = useId()
const phone = useMediaQuery(PHONE)

const enabledItems = () => [...(panel.value?.querySelectorAll<HTMLElement>('[role="menuitem"]:not([disabled])') ?? [])]

// On the document, not on the panel: Esc closes with the focus anywhere.
function onDocumentKeydown(event: KeyboardEvent): void {
  if (event.key !== 'Escape') return
  event.preventDefault()
  emit('close')
}

onMounted(async () => {
  document.addEventListener('keydown', onDocumentKeydown)
  await nextTick()
  enabledItems()[0]?.focus()
})
onBeforeUnmount(() => document.removeEventListener('keydown', onDocumentKeydown))

/** Focus went to another element: the menu closes and leaves the focus where it went. */
function onFocusout(event: FocusEvent): void {
  const next = event.relatedTarget
  if (next instanceof Node && !panel.value?.contains(next)) emit('close', false)
}

function onKeydown(event: KeyboardEvent): void {
  const items = enabledItems()
  const index = items.indexOf(document.activeElement as HTMLElement)
  if (event.key === 'ArrowDown' && items.length) {
    event.preventDefault()
    items[(index + 1) % items.length].focus()
  } else if (event.key === 'ArrowUp' && items.length) {
    event.preventDefault()
    items[(index - 1 + items.length) % items.length].focus()
  }
}

const base = 'flex min-h-8 w-full cursor-pointer items-center rounded-md px-2.5 text-left text-sm focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-fg-muted disabled:cursor-default pointer-coarse:min-h-11'
const item = `${base} text-fg hover:bg-elevated focus:bg-elevated disabled:text-fg-subtle disabled:hover:bg-transparent`
const danger = `${base} text-diff-del-fg hover:bg-diff-del-bg focus:bg-diff-del-bg`
</script>

<template>
  <div class="contents"><Teleport to="body" :disabled="!phone">
  <div class="fixed inset-0 z-40" data-test="repo-menu-backdrop" @click="emit('close')" />
  <div class="menu-scrim" aria-hidden="true" @click="emit('close')" />
  <div ref="panel" role="menu" aria-label="Mais ações" data-test="repo-menu" :class="GIT_MENU" class="top-10 w-60" @keydown="onKeydown" @focusout="onFocusout">
    <button type="button" role="menuitem" data-test="menu-history" :class="item" @click="emit('history')">Ver commits</button>
    <button type="button" role="menuitem" data-test="menu-merge" :class="item" :disabled="!canMerge" :aria-describedby="mergeReason ? reasonId : undefined" @click="emit('merge')">Mesclar uma branch…</button>
    <p v-if="mergeReason" :id="reasonId" data-test="menu-merge-reason" class="m-0 px-2.5 pb-1.5 text-xs leading-snug text-fg-muted">{{ mergeReason }}</p>
    <button type="button" role="menuitem" data-test="menu-fetch" :class="item" :disabled="!canFetch" @click="emit('fetch')">Buscar no remoto</button>
    <button type="button" role="menuitem" data-test="menu-refresh" :class="item" :disabled="!canRefresh" @click="emit('refresh')">Atualizar</button>
    <button type="button" role="menuitem" data-test="menu-copy-path" :class="item" @click="emit('copy')">Copiar caminho</button>
    <button v-if="merging" type="button" role="menuitem" data-test="menu-abort" :class="danger" @click="emit('abort')">Abortar merge</button>
  </div>
  </Teleport></div>
</template>
