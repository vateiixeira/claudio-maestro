<script setup lang="ts">
import { computed } from 'vue'
import KindMark from './KindMark.vue'
import { useProjectsStore } from '../../stores/projects'

// The emoji of a project on a tile of its color: the same in the lists, the tags and the project screen. Without a project
// (one that was removed) a grey tile keeps the place.
const props = withDefaults(defineProps<{ projectId: number | null | undefined; size?: number }>(), { size: 18 })
const projects = useProjectsStore()
const identity = computed(() => {
  const project = props.projectId == null ? undefined : projects.byId(props.projectId)
  return { emoji: project ? projects.emojiOf(project.id) : '', color: project?.color ?? 'var(--color-fg-subtle)' }
})
</script>

<template>
  <KindMark data-test="project-mark" :identity="identity" :size="size" />
</template>
