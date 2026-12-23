<script setup lang="ts">
import { RouterLink, useRoute } from 'vue-router'
import BrandMark from '../BrandMark.vue'
import IconFermata from '../icons/IconFermata.vue'
import IconSettings from '../icons/IconSettings.vue'
import CreateMenu from './CreateMenu.vue'
import { useShellNav } from '../../shellNav'
import { useSearchStore } from '../../stores/search'

// The top of every screen: where you are, the search and what you can create. On a narrow window the screens move to the
// bar at the bottom (`BottomBar`) and only the mark, the search and "Criar" stay here.
defineProps<{ compact?: boolean }>()
const { entries } = useShellNav()
const search = useSearchStore()
const route = useRoute()
</script>

<template>
  <header data-test="app-header" class="z-20 flex h-14 shrink-0 items-center gap-2 border-b border-line bg-bg pr-3 pl-4 lg:gap-4">
    <RouterLink to="/inicio" aria-label="Cláudio Maestro" title="Cláudio Maestro" class="flex shrink-0 items-center gap-2.5 rounded-md text-fg no-underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary">
      <BrandMark :size="26" />
      <span class="text-[1.0625rem] font-semibold tracking-[-0.02em] [font-stretch:88%] lg:hidden xl:inline">Cláudio Maestro</span>
    </RouterLink>
    <nav v-if="!compact" aria-label="Telas" class="flex h-full min-w-0 items-stretch gap-0.5 overflow-hidden">
      <RouterLink
        v-for="entry in entries"
        :key="entry.id"
        :to="entry.to"
        :data-test="`nav-${entry.id}`"
        :aria-current="entry.active ? 'page' : undefined"
        class="relative flex items-center gap-1.5 px-2.5 text-sm whitespace-nowrap no-underline -outline-offset-4 focus-visible:outline-2 focus-visible:outline-primary"
        :class="entry.active ? 'nav-on font-semibold text-fg' : 'text-fg-muted hover:text-fg'"
      >
        {{ entry.label }}
        <span v-if="entry.waiting" class="flex items-center gap-1 font-semibold text-secondary">
          <IconFermata :size="13" /><span data-test="inbox-count" class="tabular-nums">{{ entry.waiting }}</span><span class="sr-only"> {{ entry.waiting === 1 ? 'espera' : 'esperam' }} você</span>
        </span>
      </RouterLink>
    </nav>
    <span class="grow" />
    <button
      type="button"
      data-test="search-toggle"
      aria-keyshortcuts="Control+K Meta+K"
      :aria-expanded="search.isOpen"
      aria-haspopup="dialog"
      title="Buscar (Ctrl K)"
      class="flex h-9 shrink-0 cursor-pointer items-center gap-2 rounded-lg border border-line-strong bg-surface text-sm text-fg-muted hover:border-fg-subtle hover:text-fg focus-visible:outline-2 focus-visible:outline-primary"
      :class="compact ? 'size-11 justify-center border-transparent bg-transparent' : 'px-2.5 2xl:w-64'"
      @click="search.open()"
    >
      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" class="shrink-0" aria-hidden="true"><circle cx="11" cy="11" r="7" /><path d="m16.500 16.500 4.500 4.500" /></svg>
      <span :class="compact ? 'sr-only' : ''">Buscar</span>
      <kbd v-if="!compact" class="ml-auto rounded border border-line-strong px-1.5 font-sans text-xs text-fg-subtle">Ctrl K</kbd>
    </button>
    <CreateMenu :compact="compact" />
    <RouterLink
      v-if="!compact"
      to="/preferencias"
      data-test="preferences"
      title="Preferências"
      aria-label="Preferências"
      :aria-current="route.name === 'preferences' ? 'page' : undefined"
      class="grid size-9 shrink-0 place-items-center rounded-lg no-underline hover:bg-card hover:text-fg focus-visible:outline-2 focus-visible:outline-primary"
      :class="route.name === 'preferences' ? 'bg-card text-fg' : 'text-fg-muted'"
    ><IconSettings :size="18" /></RouterLink>
  </header>
</template>

<style scoped>
/* The screen in use sits on the edge of the header, in the ivory of the baton. */
.nav-on::after { content: ''; position: absolute; inset: auto 10px -1px; height: 2px; background: var(--color-primary); }
</style>
