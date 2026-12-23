<script setup lang="ts">
import { computed } from 'vue'
import KindMark from '../ui/KindMark.vue'
import ProjectMark from '../ui/ProjectMark.vue'
import { REQUEST_EXAMPLES } from '../../conversation/requestExamples'
import type { Identity } from '../../identity'
import { useProjectsStore } from '../../stores/projects'

// The first screen of a conversation: where it happens, who answers, and requests that fill the field below.
const props = defineProps<{ projectId: number | null; agent: Identity }>()
defineEmits<{ use: [text: string] }>()
const projects = useProjectsStore()
const project = computed(() => (props.projectId == null ? undefined : projects.byId(props.projectId)))
</script>

<template>
  <section data-test="conversation-start" class="flex max-w-[44rem] flex-col gap-6 py-6 sm:py-12">
    <div class="flex flex-col gap-2">
      <h2 class="m-0 text-[1.625rem] leading-tight font-semibold tracking-[-0.025em] text-balance [font-stretch:88%]">O que vamos fazer?</h2>
      <p class="m-0 flex flex-wrap items-center gap-x-2 gap-y-1 text-[0.9375rem] text-fg-muted">
        <KindMark :identity="agent" :size="20" /><span class="text-fg">{{ agent.name }}</span>
        <template v-if="project && project.kind !== 'scratch'"><span>trabalha em</span><ProjectMark :project-id="project.id" :size="20" /><span class="text-fg">{{ project.name }}</span></template>
        <span v-else>responde sem projeto</span>
      </p>
    </div>
    <ul aria-label="Exemplos de pedido" class="m-0 flex list-none flex-col border-t border-line p-0">
      <li v-for="example in REQUEST_EXAMPLES" :key="example.title" class="border-b border-line">
        <button type="button" data-test="start-example" class="grid min-h-12 w-full cursor-pointer gap-x-4 gap-y-0.5 border-0 bg-transparent px-1 py-2.5 text-left text-sm hover:bg-panel focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-primary sm:grid-cols-[12rem_1fr]" @click="$emit('use', example.text)">
          <span class="font-medium text-fg">{{ example.title }}</span><span class="text-fg-muted">{{ example.text.trim() }}</span>
        </button>
      </li>
    </ul>
    <p class="m-0 text-sm text-fg-subtle">Tocar num exemplo só preenche o campo. Você completa e envia.</p>
  </section>
</template>
