<script setup lang="ts">
defineProps<{ label: string; count?: number; pressed?: boolean }>()
defineEmits<{ toggle: [] }>()
</script>

<!-- One choice of a filter, always on the screen. The one in use takes the ivory edge of a selection. -->
<template>
  <button
    type="button"
    data-test="filter-chip"
    :aria-pressed="pressed ? 'true' : 'false'"
    class="inline-flex h-8 cursor-pointer items-center gap-[7px] rounded-lg border px-3 text-[0.8125rem] whitespace-nowrap hover:bg-card hover:text-fg focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary pointer-coarse:h-11"
    :class="pressed ? 'border-primary bg-card font-medium text-fg' : 'border-line-strong text-fg-muted'"
    @click="$emit('toggle')"
  >
    <slot name="icon" />
    <span>{{ label }}</span>
    <span v-if="count !== undefined" data-test="filter-chip-count" class="text-xs text-fg-subtle tabular-nums">{{ count }}</span>
  </button>
</template>
