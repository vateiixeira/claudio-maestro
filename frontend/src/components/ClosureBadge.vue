<script setup lang="ts">
import { computed } from 'vue'
import { CLOSURE_BADGE_CLASS, CLOSURE_MARK_CLASS, CLOSURE_LABELS, shownVerdict } from '../closure'
import type { Session } from '../types/api'
import IconAlert from './icons/IconAlert.vue'
import IconCheck from './icons/IconCheck.vue'
import IconFermata from './icons/IconFermata.vue'

const props = defineProps<{ session: Pick<Session, 'display_state' | 'closure_verdict'>; compact?: boolean }>()
// In a narrow line the verdict is a shape, never a bare dot: the fermata of what waits for the person, a check, an alert.
const MARKS = { can_close: IconCheck, user_action: IconFermata, incomplete: IconAlert }
const verdict = computed(() => shownVerdict(props.session))
</script>

<template>
  <span
    v-if="verdict && compact"
    data-test="closure-mark"
    role="img"
    :title="CLOSURE_LABELS[verdict]"
    :aria-label="CLOSURE_LABELS[verdict]"
    class="inline-flex shrink-0"
    :class="CLOSURE_MARK_CLASS[verdict]"
  >
    <component :is="MARKS[verdict]" :size="12" />
  </span>
  <span
    v-else-if="verdict"
    data-test="closure-badge"
    class="shrink-0 rounded-md border px-1.5 text-xs"
    :class="CLOSURE_BADGE_CLASS[verdict]"
  >{{ CLOSURE_LABELS[verdict] }}</span>
</template>
