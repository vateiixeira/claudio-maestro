<script setup lang="ts">
// The frame of a screen: the name of the screen, one line of what is in it now (`lead`), its actions, and the content.
defineProps<{ title: string; lead?: string }>()
</script>
<template>
  <div class="page-frame">
    <header class="page-heading">
      <div class="min-w-0 grow"><h1>{{ title }}</h1><p v-if="lead || $slots.lead" class="page-lead"><slot name="lead">{{ lead }}</slot></p></div>
      <div v-if="$slots.actions" class="page-actions"><slot name="actions" /></div>
    </header>
    <div class="page-body"><slot /></div>
  </div>
</template>
<style src="./page-frame.css"></style>
