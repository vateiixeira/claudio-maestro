<script setup lang="ts">
defineProps<{ title: string; count?: number }>()
</script>

<template>
  <div data-test="group-header" class="flex h-[34px] items-center gap-2 border-b border-line-strong">
    <slot name="icon" />
    <span class=" text-xs font-semibold text-fg-subtle">{{ title }}</span>
    <span v-if="count !== undefined" data-test="group-header-count" class=" text-[0.71875rem] text-fg-subtle tabular-nums">{{ count }}</span>
    <span class="flex-1" />
    <slot />
  </div>
</template>
