<script setup lang="ts">
defineProps<{ title: string; count?: number }>()
</script>

<!-- Title of a section: the name, how many there are and, at the end of the line, what can be done with all of them. -->
<template>
  <div data-test="group-header" class="flex min-h-10 flex-wrap items-center gap-x-2 gap-y-1 border-b border-line-strong pb-1">
    <slot name="icon" />
    <span class="text-[0.9375rem] font-semibold text-fg">{{ title }}</span>
    <span v-if="count !== undefined" data-test="group-header-count" class="text-[0.8125rem] text-fg-subtle tabular-nums">{{ count }}</span>
    <span class="flex-1" />
    <slot />
  </div>
</template>
