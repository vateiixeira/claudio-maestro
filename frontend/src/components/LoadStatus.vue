<script setup lang="ts">
import { loadEverything } from '../stores/realtime'
import { useProjectsStore } from '../stores/projects'
import { BTN } from './ui/buttonStyles'

defineProps<{ state: 'loading' | 'error' }>()

const projects = useProjectsStore()
function retry() {
  loadEverything().catch(() => {
    // The projects store keeps the error and this block shows it.
  })
}
</script>

<template>
  <p v-if="state === 'loading'" data-test="load-loading" class="m-0 py-10 text-center text-fg-muted">Carregando…</p>
  <div v-else data-test="load-error" role="alert" class="flex flex-col items-center gap-3 py-10 text-center">
    <p class="m-0 text-[0.9375rem] text-diff-del-fg">Não foi possível carregar as conversas. Confira se o Maestro está rodando e tente de novo. {{ projects.loadError }}</p>
    <button type="button" data-test="load-retry" :class="BTN" @click="retry">Tentar de novo</button>
  </div>
</template>
