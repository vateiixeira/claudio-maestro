<script setup lang="ts">
import { inject } from 'vue'
import { MOBILE_NAVIGATION_KEY } from '../../mobileNavigation'

const navigation = inject(MOBILE_NAVIGATION_KEY, undefined)
</script>

<template>
  <button
    v-if="navigation?.enabled.value"
    type="button"
    class="flex h-9 w-8 shrink-0 cursor-pointer items-center justify-center rounded-md border-0 bg-transparent text-fg-muted hover:bg-card hover:text-fg focus-visible:outline-2 focus-visible:outline-primary"
    aria-label="Abrir navegação"
    :aria-expanded="navigation.open.value"
    @click="navigation.toggle($event.currentTarget as HTMLElement)"
  >
    <svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" aria-hidden="true"><path d="M4 6h16M4 12h16M4 18h16" /></svg>
  </button>
</template>
