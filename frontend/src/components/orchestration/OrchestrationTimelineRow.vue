<script setup lang="ts">
import { computed } from 'vue'
import { RouterLink } from 'vue-router'
import { timelineText } from '../../orchestration/timeline'
import type { DockTimelineEntry } from '../../types/api'

// A line the orchestration leaves in the conversation of the coordinator: a worker started (with the way to its
// conversation) or a permission request that closed (who answered it, and why).
const props = defineProps<{ entry: DockTimelineEntry }>()

const sentence = computed(() => timelineText(props.entry))
const workerSession = computed(() => (props.entry.kind === 'start' ? props.entry.workerSessionId : null))
</script>

<template>
  <div data-test="orchestration-timeline-row" :data-kind="entry.kind" class="flex min-w-0 flex-col py-[3px] text-[0.8125rem] text-fg-muted">
    <div class="flex min-w-0 items-center gap-2">
      <span class="min-w-0 truncate" :title="sentence.text">{{ sentence.text }}</span>
      <RouterLink
        v-if="workerSession"
        :to="`/sessions/${workerSession}`"
        data-test="orchestration-timeline-open"
        class="shrink-0 font-medium text-fg underline decoration-line-strong underline-offset-4 hover:decoration-fg focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
      >Abrir</RouterLink>
    </div>
    <span v-if="sentence.detail" data-test="orchestration-timeline-detail" class="break-words text-fg-subtle">{{ sentence.detail }}</span>
  </div>
</template>
