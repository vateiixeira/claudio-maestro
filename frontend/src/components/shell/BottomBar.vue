<script setup lang="ts">
import { computed } from 'vue'
import { RouterLink } from 'vue-router'
import IconNav from '../icons/IconNav.vue'
import { useShellNav } from '../../shellNav'

// The bar of a phone (and of a narrow window): four screens and "Mais", which raises a sheet with everything else.
defineProps<{ moreOpen: boolean }>()
defineEmits<{ more: [trigger: HTMLElement] }>()
const { entries } = useShellNav()
const primary = computed(() => entries.value.filter((e) => e.primary))
const elsewhere = computed(() => !primary.value.some((e) => e.active))
const ITEM = 'relative flex min-h-14 min-w-0 flex-1 cursor-pointer flex-col items-center justify-center gap-1 border-0 bg-transparent px-1 text-[0.6875rem] no-underline -outline-offset-4 focus-visible:outline-2 focus-visible:outline-primary'
</script>

<template>
  <nav data-test="bottom-bar" aria-label="Telas" class="z-20 flex shrink-0 items-stretch border-t border-line bg-bg pb-[env(safe-area-inset-bottom)]">
    <RouterLink
      v-for="entry in primary"
      :key="entry.id"
      :to="entry.to"
      :data-test="`nav-${entry.id}`"
      :aria-current="entry.active ? 'page' : undefined"
      :class="[ITEM, entry.active ? 'font-semibold text-primary' : 'text-fg-muted']"
    >
      <span class="relative">
        <IconNav :id="entry.id" />
        <span v-if="entry.waiting" class="absolute -top-1.5 left-3.5 grid h-[17px] min-w-[17px] place-items-center rounded-full bg-secondary px-1 text-[0.6875rem] leading-none font-bold text-secondary-fg tabular-nums">
          <span data-test="inbox-count">{{ entry.waiting }}</span><span class="sr-only"> {{ entry.waiting === 1 ? 'espera' : 'esperam' }} você</span>
        </span>
      </span>
      {{ entry.label }}
    </RouterLink>
    <button type="button" data-test="nav-more" :aria-expanded="moreOpen" aria-haspopup="dialog" :class="[ITEM, elsewhere || moreOpen ? 'font-semibold text-primary' : 'text-fg-muted']" @click="$emit('more', $event.currentTarget as HTMLElement)">
      <IconNav id="more" />Mais
    </button>
  </nav>
</template>
