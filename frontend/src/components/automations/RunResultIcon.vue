<script setup lang="ts">
import type { RunStatus } from '../../types/automations'
import IconAlert from '../icons/IconAlert.vue'
import IconCheck from '../icons/IconCheck.vue'
import IconCircle from '../icons/IconCircle.vue'
import IconPendulum from '../icons/IconPendulum.vue'

// How a run ended, by shape and color: the word is always written beside it.
defineProps<{ status: RunStatus | null | undefined; size?: number }>()
</script>

<template>
  <span class="inline-flex shrink-0" aria-hidden="true">
    <IconAlert v-if="status === 'dispatch_failed' || status === 'skipped_needs_interactive_auth'" :size="size ?? 14" class="text-diff-del-fg" />
    <IconCheck v-else-if="status === 'completed'" :size="size ?? 14" class="text-ok" />
    <IconPendulum v-else-if="status === 'pending' || status === 'dispatching' || status === 'dispatched'" :size="size ?? 14" class="text-ok" />
    <IconCircle v-else :size="size ?? 14" class="text-fg-subtle" />
  </span>
</template>
