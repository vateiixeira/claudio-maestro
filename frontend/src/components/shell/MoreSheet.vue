<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { RouterLink, useRoute } from 'vue-router'
import IconClose from '../icons/IconClose.vue'
import IconFermata from '../icons/IconFermata.vue'
import IconNav from '../icons/IconNav.vue'
import AppSidebar from '../sidebar/AppSidebar.vue'
import { useShellNav } from '../../shellNav'
import { useSearchStore } from '../../stores/search'

// "Mais", on a phone: the screens and, below them, what the column of the desktop shows (bots, open conversations, limits).
// `everywhere`: the bar is hidden behind a conversation, so the sheet carries all the screens and the search.
const props = defineProps<{ everywhere?: boolean }>()
const emit = defineEmits<{ close: [restoreFocus: boolean] }>()
const { entries } = useShellNav()
const search = useSearchStore()
const route = useRoute()
const shown = computed(() => entries.value.filter((e) => props.everywhere || !e.primary))
const panel = ref<HTMLElement | null>(null)

function onKey(event: KeyboardEvent) {
  // A dialog or a menu above the sheet answers first.
  if (event.defaultPrevented) return
  if (event.key === 'Escape') {
    event.preventDefault()
    emit('close', true)
    return
  }
  if (event.key !== 'Tab' || !panel.value?.contains(document.activeElement)) return
  const focusable = [...panel.value.querySelectorAll<HTMLElement>('a[href], button:not([disabled]), input:not([disabled]), summary, [tabindex="0"]')].filter((element) => element.getClientRects().length > 0)
  const first = focusable[0], last = focusable.at(-1)
  if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last?.focus() }
  else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first?.focus() }
}
onMounted(() => {
  document.addEventListener('keydown', onKey)
  panel.value?.querySelector<HTMLElement>('a[href]')?.focus({ preventScroll: true })
})
onBeforeUnmount(() => document.removeEventListener('keydown', onKey))

function openSearch() {
  emit('close', false)
  search.open()
}
</script>

<template>
  <div class="fixed inset-0 z-40 flex flex-col justify-end">
    <button type="button" class="absolute inset-0 cursor-default border-0 bg-bg/70" aria-label="Fechar navegação" tabindex="-1" @click="emit('close', true)" />
    <section ref="panel" data-test="more-sheet" role="dialog" aria-modal="true" aria-label="Mais" class="more-sheet relative flex max-h-[88dvh] min-h-0 flex-col rounded-t-2xl border-t border-line-strong bg-panel">
      <div class="flex shrink-0 items-center gap-2 pt-3 pr-2 pl-4">
        <h2 class="m-0 grow text-base font-semibold">Mais</h2>
        <button v-if="everywhere" type="button" data-test="sheet-search" class="h-11 cursor-pointer rounded-lg border-0 bg-transparent px-3 text-sm text-fg-muted hover:text-fg" @click="openSearch">Buscar</button>
        <button type="button" data-test="sheet-close" aria-label="Fechar" class="grid size-11 cursor-pointer place-items-center rounded-lg border-0 bg-transparent text-fg-muted hover:text-fg" @click="emit('close', true)"><IconClose :size="18" /></button>
      </div>
      <nav aria-label="Outras telas" class="grid shrink-0 grid-cols-3 gap-1 px-3 pb-3 sm:grid-cols-5">
        <RouterLink
          v-for="entry in [...shown, { id: 'preferences', label: 'Preferências', to: '/preferencias', active: route.name === 'preferences', waiting: 0 }]"
          :key="entry.id"
          :to="entry.to"
          :data-test="entry.id === 'preferences' ? 'preferences' : `nav-${entry.id}`"
          :aria-current="entry.active ? 'page' : undefined"
          class="flex min-h-16 flex-col items-center justify-center gap-1.5 rounded-lg text-xs no-underline focus-visible:outline-2 focus-visible:outline-primary"
          :class="entry.active ? 'bg-card font-semibold text-primary' : 'text-fg-muted hover:bg-card hover:text-fg'"
        >
          <IconNav :id="entry.id" />
          <span class="flex items-center gap-1">{{ entry.label }}<span v-if="entry.waiting" class="flex items-center gap-0.5 font-semibold text-secondary"><IconFermata :size="11" />{{ entry.waiting }}</span></span>
        </RouterLink>
      </nav>
      <AppSidebar sheet class="min-h-0 flex-1 border-t border-line" />
    </section>
  </div>
</template>

<style scoped>
.more-sheet { animation: maestro-sheet 240ms var(--ease-maestro) both; padding-bottom: env(safe-area-inset-bottom); }
</style>
