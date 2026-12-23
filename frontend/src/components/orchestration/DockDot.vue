<script setup lang="ts">
import type { DockTone } from '../../orchestration/dockState'
import IconAlert from '../icons/IconAlert.vue'
import IconCheck from '../icons/IconCheck.vue'
import IconCircle from '../icons/IconCircle.vue'
import IconFermata from '../icons/IconFermata.vue'
import IconPendulum from '../icons/IconPendulum.vue'

// The state of a helper, or of all of them in the pill: the same shapes as the rest of the app. The fermata is only for the
// one that waits for the person.
const props = defineProps<{ tone: DockTone }>()

const MARKS = {
  person: [IconFermata, 'text-secondary'],
  red: [IconAlert, 'text-diff-del-fg'],
  yellow: [IconCircle, 'text-warning-soft'],
  working: [IconPendulum, 'text-ok'],
  green: [IconCheck, 'text-fg-muted'],
  gray: [IconCircle, 'text-fg-subtle'],
} as const
</script>

<template>
  <component :is="MARKS[props.tone][0]" :size="14" data-test="worker-dock-mark" aria-hidden="true" class="shrink-0" :class="MARKS[props.tone][1]" />
</template>
