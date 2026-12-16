<script setup lang="ts">
import PageFrame from '../components/ui/PageFrame.vue'

// The route gives `id`: the next task reads it.
defineProps<{ id: string }>()

// Only the frame: the next tasks fill the page in and give it its texts (the title here is a placeholder).
</script>

<template>
  <PageFrame title="Runs" data-test="automation-runs-page" />
</template>
