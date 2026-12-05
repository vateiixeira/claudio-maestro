<script setup lang="ts">
import { computed, ref } from 'vue'
import { errorMessage, openInSystem } from '../../api/http'

const props = defineProps<{ href: string }>()
const error = ref('')
const path = computed(() => {
  try {
    const value = new URL(props.href, 'http://maestro.local').searchParams.get('caminho')
    return value?.startsWith('/') ? value : null
  } catch {
    return null
  }
})

async function openSystem(): Promise<void> {
  if (!path.value) return
  error.value = ''
  try {
    await openInSystem(path.value)
  } catch (e) {
    error.value = errorMessage(e)
  }
}
</script>

<template>
  <span class="inline-flex shrink-0 items-center gap-1">
    <a
      :href="href"
      target="_blank"
      rel="noopener noreferrer"
      data-test="md-view"
      title="Ler o arquivo numa aba nova"
      class="shrink-0 rounded-md border border-line-strong px-2 py-0.5 text-xs text-fg-muted no-underline hover:bg-elevated hover:text-fg focus-visible:outline-2 focus-visible:outline-primary"
    >Ver</a>
    <button
      v-if="path"
      type="button"
      data-test="md-open-system"
      title="Abrir o arquivo no aplicativo padrão do sistema"
      class="shrink-0 rounded-md border border-line-strong px-2 py-0.5 text-xs text-fg-muted hover:bg-elevated hover:text-fg focus-visible:outline-2 focus-visible:outline-primary"
      @click="openSystem"
    >Abrir</button>
    <span v-if="error" role="alert" class="text-xs text-diff-del-fg">{{ error }}</span>
  </span>
</template>
