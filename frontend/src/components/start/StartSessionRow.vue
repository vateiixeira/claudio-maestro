<script setup lang="ts">
import { computed } from 'vue'
import { RouterLink } from 'vue-router'
import BotTag from '../bots/BotTag.vue'
import ClosureBadge from '../ClosureBadge.vue'
import DisplayStateIcon from '../DisplayStateIcon.vue'
import ProjectTag from '../conversation/ProjectTag.vue'
import SessionActivity from '../conversation/SessionActivity.vue'
import { sessionRoute } from '../../bots/routes'
import { waitingReason } from '../../conversationList'
import { isFailedRound, waitsForYou } from '../../conversation/needsYou'
import { formatActivity } from '../../format'
import { sessionTitle } from '../../sessionTitle'
import type { Session } from '../../types/api'
import { isWorking } from '../../sessionState'

// One conversation in the columns of the start screen: the state, the title and one line under it with what
// stands out (what it asks for, closure or finished plan), the project, and the activity (running) or the short summary (waiting).
// The whole row opens the conversation.
const props = defineProps<{ session: Session }>()

const running = computed(() => isWorking(props.session))
const wantsYou = computed(() => waitsForYou(props.session))
// A bot's conversation opens on the bot's page, and the bot takes the place of the project.
const target = computed(() => sessionRoute(props.session))
</script>

<template>
  <RouterLink
    :to="target"
    class="flex min-w-0 items-start gap-3 border-b border-line px-1 py-3 text-fg no-underline hover:bg-panel focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
  >
    <DisplayStateIcon class="mt-[3px]" :display="session.display_state" :quiet="!wantsYou" :failed="isFailedRound(session)" :size="16" />
    <span class="flex min-w-0 grow flex-col gap-0.5">
      <span class="line-clamp-2 text-[0.9375rem] leading-snug" :class="session.unread ? 'font-semibold' : 'font-normal'">{{ sessionTitle(session) }}</span>
      <!-- A narrow column with a badge has no room for all of it: the rest goes to a second line, never into the next column. -->
      <span class="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1 text-xs text-fg-muted">
        <span v-if="wantsYou" data-test="start-row-reason" class="shrink-0 font-medium text-secondary-soft">{{ waitingReason(session) }}</span>
        <ClosureBadge :session="session" />
        <span
          v-if="session.plan_done"
          data-test="row-plan-done"
          class="shrink-0 rounded-full border border-ok/40 px-1.5 text-[0.6875rem] text-ok-soft"
        >Plano concluído</span>
        <BotTag v-if="session.bot" class="max-w-full" :bot="session.bot" />
        <ProjectTag v-else class="max-w-full" :project-id="session.project_id" />
        <SessionActivity v-if="running" class="flex-1 basis-24" :session="session" />
        <span v-else-if="session.digest_short" data-test="row-digest" class="min-w-0 flex-1 basis-24 truncate">{{ session.digest_short }}</span>
        <span v-if="!running" data-test="start-row-time" class="ml-auto shrink-0 text-xs text-fg-subtle tabular-nums">{{ formatActivity(session.last_activity_at) }}</span>
      </span>
    </span>
  </RouterLink>
</template>
