<script setup lang="ts">
import { RouterLink, type RouteLocationRaw } from 'vue-router'

// The few numbers a screen opens with, in one strip divided by thin lines: no cards, and no more than five.
export interface Figure {
  id: string
  value: string | number
  label: string
  /** One line of support, smaller. */
  detail?: string
  to?: RouteLocationRaw
}
defineProps<{ figures: Figure[]; label: string }>()
</script>

<template>
  <ul data-test="figure-strip" :aria-label="label" class="figure-strip m-0 grid list-none border-y border-line-strong p-0">
    <li v-for="figure in figures" :key="figure.id" class="min-w-0">
      <component :is="figure.to ? RouterLink : 'div'" v-bind="figure.to ? { to: figure.to } : {}" :data-test="`figure-${figure.id}`" class="flex h-full flex-col gap-0.5 px-4 py-3.5 text-fg no-underline" :class="{ 'hover:bg-panel focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-primary': figure.to }">
        <span class="flex items-center gap-2 text-[1.75rem] leading-none font-semibold tracking-tight tabular-nums [font-stretch:88%]"><slot :name="`icon-${figure.id}`" />{{ figure.value }}</span>
        <span class="text-sm text-fg-muted">{{ figure.label }}</span>
        <span v-if="figure.detail" class="truncate text-xs text-fg-subtle">{{ figure.detail }}</span>
      </component>
    </li>
  </ul>
</template>

<style scoped>
.figure-strip { grid-template-columns: repeat(auto-fit, minmax(9rem, 1fr)); }
.figure-strip > li { box-shadow: -1px 0 0 var(--color-line); }
.figure-strip { overflow: hidden; }
</style>
