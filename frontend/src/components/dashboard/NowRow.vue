<script setup lang="ts">
import { computed } from 'vue'
import { RouterLink } from 'vue-router'
import BotTag from '../bots/BotTag.vue'
import DisplayStateIcon from '../DisplayStateIcon.vue'
import ProjectTag from '../conversation/ProjectTag.vue'
import SessionActivity from '../conversation/SessionActivity.vue'
import { BTN, BTN_QUIET } from '../ui/buttonStyles'
import { sessionRoute } from '../../bots/routes'
import { waitingReason } from '../../conversationList'
import { isFailedRound, waitsForYou } from '../../conversation/needsYou'
import { usePendingDecision } from '../../conversation/pendingDecision'
import { formatActivity } from '../../format'
import { sessionTitle } from '../../sessionTitle'
import type { Session } from '../../types/api'

// One line of "Agora": state, title, project, what it is doing and when. A pending tool permission is answered right here,
// under the command it asks to run. The columns follow the width of the row, not of the window.
const props = defineProps<{ session: Session }>()

const decision = usePendingDecision(() => props.session)
// A round that ended in error calls nobody: the sign and these words are all that says it.
const failed = computed(() => props.session.display_state === 'waiting' && isFailedRound(props.session))
</script>

<template>
  <div data-test="now-row" class="group @container relative border-b border-line hover:bg-card focus-within:bg-card">
    <div
      data-test="now-row-grid"
      class="grid min-h-11 grid-cols-[0.875rem_minmax(0,1fr)_auto] items-start gap-x-3 gap-y-1 px-2.5 py-2.5 @3xl:grid-cols-[0.875rem_minmax(0,1.1fr)_10rem_minmax(0,1fr)_4.25rem] @3xl:items-center @3xl:gap-x-4 @3xl:py-2"
    >
      <DisplayStateIcon class="mt-1 @3xl:mt-0" :display="session.display_state" :size="13" :quiet="!waitsForYou(session)" :failed="failed" />
      <RouterLink
        data-test="now-row-link"
        :to="sessionRoute(session)"
        class="line-clamp-2 min-w-0 text-sm font-medium text-fg no-underline after:absolute after:inset-0 focus-visible:outline-none! focus-visible:after:ring-2 focus-visible:after:ring-primary focus-visible:after:ring-inset @3xl:block @3xl:truncate"
      >{{ sessionTitle(session) }}</RouterLink>
      <!-- Narrow: the project and what it is doing share one line under the title. Wide: `contents` hands each its column. -->
      <div data-test="now-row-meta" class="col-span-2 col-start-2 row-start-2 flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1 @3xl:contents">
        <span data-test="now-row-project" class="flex min-w-0"><BotTag v-if="session.bot" :bot="session.bot" /><ProjectTag v-else :project-id="session.project_id" /></span>
        <span data-test="now-row-activity" class="flex max-w-full min-w-0 empty:hidden @3xl:empty:flex"><span v-if="failed" data-test="now-row-failed" class="min-w-0 truncate text-xs text-diff-del-fg">{{ waitingReason(session) }}</span><SessionActivity v-else :session="session" /></span>
      </div>
      <span data-test="now-row-time" class="col-start-3 row-start-1 pt-0.5 text-right text-xs whitespace-nowrap text-fg-subtle tabular-nums @3xl:col-start-auto @3xl:row-start-auto @3xl:pt-0">{{ formatActivity(session.last_activity_at) }}</span>
    </div>
    <div v-if="decision.pending.value && !decision.answered.value" class="relative z-10 pr-2.5 pb-3 pl-9">
      <p
        v-if="decision.pending.value.summary"
        data-test="now-pending-summary"
        :title="decision.pending.value.summary"
        class="m-0 mb-2.5 line-clamp-3 font-mono text-xs leading-relaxed break-all text-code-fg"
      >{{ decision.pending.value.summary }}</p>
      <div class="flex gap-2">
        <button
          type="button"
          data-test="now-allow"
          :disabled="decision.sending.value !== null"
          :class="[BTN, 'max-sm:grow']"
          :aria-label="`Permitir ${decision.pending.value.tool_name} em ${session.title}`"
          @click="decision.decide('allow_once')"
        >Permitir</button>
        <button
          type="button"
          data-test="now-deny"
          :disabled="decision.sending.value !== null"
          :class="[BTN_QUIET, 'max-sm:grow']"
          :aria-label="`Negar ${decision.pending.value.tool_name} em ${session.title}`"
          @click="decision.decide('deny')"
        >Negar</button>
      </div>
    </div>
    <p v-if="decision.answered.value" role="status" class="m-0 pb-2.5 pl-9 text-xs text-fg-muted">Resposta enviada. Atualizando…</p>
    <p v-if="decision.error.value" role="alert" class="m-0 pb-2.5 pl-9 text-xs text-diff-del-fg">{{ decision.error.value }}</p>
  </div>
</template>
