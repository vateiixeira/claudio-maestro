<script setup lang="ts">
import PageFrame from '../components/ui/PageFrame.vue'

// The route gives `runId`: the next task reads it.
defineProps<{ runId: string }>()

// Only the frame: the next tasks fill the page in and give it its texts (the title here is a placeholder).
</script>

<template>
  <PageFrame title="Run" data-test="automation-run-page" />
</template>
