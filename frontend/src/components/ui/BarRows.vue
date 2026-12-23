<script setup lang="ts">
import { computed } from 'vue'
import { RouterLink, type RouteLocationRaw } from 'vue-router'
import KindMark from './KindMark.vue'
import ProjectMark from './ProjectMark.vue'
import type { Identity } from '../../identity'

// Quantities side by side: the name, a bar on the same scale for all, and the value written at the end.
export interface BarRow {
  key: string | number
  label: string
  /** A detail beside the name (the branch of a project). */
  note?: string
  value: number
  /** The value as the person reads it ("12 min", "3 entregas"); the number alone without it. */
  text?: string
  color?: string
  projectId?: number | null
  identity?: Pick<Identity, 'emoji' | 'color'>
  to?: RouteLocationRaw
}
const props = defineProps<{ rows: BarRow[]; /** The full width of the bar; the largest value without it. */ max?: number; label?: string }>()
const top = computed(() => props.max ?? Math.max(1, ...props.rows.map((r) => r.value)))
const width = (value: number) => (value <= 0 ? 0 : Math.max(1.5, Math.min(100, (value / top.value) * 100)))
</script>

<template>
  <ul data-test="bar-rows" :aria-label="label" class="m-0 flex list-none flex-col p-0">
    <li v-for="row in rows" :key="row.key">
      <component :is="row.to ? RouterLink : 'div'" v-bind="row.to ? { to: row.to } : {}" data-test="bar-row" class="grid min-h-9 grid-cols-[minmax(6rem,14rem)_minmax(3rem,1fr)_auto] items-center gap-3 py-1.5 text-sm text-fg no-underline pointer-coarse:min-h-11" :class="{ 'hover:bg-panel focus-visible:outline-2 focus-visible:outline-primary': row.to }">
        <span class="flex min-w-0 items-center gap-2">
          <ProjectMark v-if="row.projectId !== undefined" :project-id="row.projectId" />
          <KindMark v-else-if="row.identity" :identity="row.identity" :size="18" />
          <span class="truncate">{{ row.label }}</span>
          <span v-if="row.note" data-test="bar-note" class="min-w-0 shrink-[99] truncate font-mono text-xs text-fg-subtle">{{ row.note }}</span>
        </span>
        <span class="h-1.5 overflow-hidden rounded-full bg-elevated" aria-hidden="true"><span class="block h-full rounded-full" :style="{ width: `${width(row.value)}%`, backgroundColor: row.color ?? row.identity?.color ?? 'var(--color-fg-muted)' }" /></span>
        <span class="text-right text-[0.8125rem] whitespace-nowrap text-fg-muted tabular-nums">{{ row.text ?? row.value }}</span>
      </component>
    </li>
  </ul>
</template>
