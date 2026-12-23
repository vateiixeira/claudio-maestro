<script setup lang="ts">
import { computed, ref } from 'vue'
import { RouterLink, useRoute } from 'vue-router'
import AutomationCalendarIcon from '../automations/AutomationCalendarIcon.vue'
import ClosureBadge from '../ClosureBadge.vue'
import CronBadge from '../CronBadge.vue'
import DisplayStateIcon from '../DisplayStateIcon.vue'
import ProjectMark from '../ui/ProjectMark.vue'
import MarkIcon from '../MarkIcon.vue'
import MarkPopover from '../marks/MarkPopover.vue'
import { contextPoint } from '../marks/menuPoint'
import { isQuietSession, sidebarItemClass, sidebarNestedItemClass } from './itemClass'
import { hasRequest, markChipText, markLabels, untilShort } from '../../conversation/marks'
import { isFailedRound, waitsForYou } from '../../conversation/needsYou'
import { waitingReason } from '../../conversationList'
import { attentionActivity } from '../../conversation/rowActivity'
import { isWorking } from '../../sessionState'
import { CLOSURE_LABELS, shownVerdict } from '../../closure'
import { formatActivity, formatElapsedShort } from '../../format'
import { useMinuteClock } from '../../minuteClock'
import { useLabelsStore } from '../../stores/labels'
import { useProjectsStore } from '../../stores/projects'
import { worktreeLabel } from '../../worktree'
import { CHAT_KIND_AUTOMATION } from '../../automations/textsLinks'
import { botRoute } from '../../bots/routes'
import { sessionTitle } from '../../sessionTitle'
import type { Session } from '../../types/api'

const WORKER_LABEL = 'Ajudante de outra conversa'
// `botId`: the row belongs to the conversations of a bot, which open on the page of the bot instead of their own page.
// `automationRun`: a run of an automation opened the conversation, which the row marks with a calendar.
const props = withDefaults(
  defineProps<{ session: Session; hideProject?: boolean; nested?: boolean; botId?: string; automationRun?: boolean }>(),
  { hideProject: false, nested: false, botId: undefined, automationRun: false },
)
const route = useRoute()
const projects = useProjectsStore()
const labels = useLabelsStore()
const project = computed(() => projects.byId(props.session.project_id))
const worktree = computed(() => worktreeLabel(props.session))
const target = computed(() => (props.botId ? botRoute(props.botId, props.session.session_id) : { name: 'session', params: { id: props.session.session_id } }))
const active = computed(() => {
  if (!props.botId) return route.name === 'session' && route.params.id === props.session.session_id
  if (route.name !== 'bot' || route.params.id !== props.botId) return false
  const open = route.query.chat
  return open === props.session.session_id || (!open && props.session.bot?.home === true)
})
const prominent = computed(() => isWorking(props.session) || waitsForYou(props.session))
const now = useMinuteClock()
const age = computed(() => formatElapsedShort(props.session.last_activity_at, now.value))
const lastInteraction = computed(() => `Última interação ${formatActivity(props.session.last_activity_at)}`)
const status = computed(() => {
  const session = props.session
  if (session.display_state === 'running' && session.stalled_since != null) return { label: 'Parece parada', tone: 'text-warning-soft' }
  if (session.display_state === 'running') return { label: 'Rodando', tone: 'text-ok-soft' }
  if (session.display_state === 'background') return { label: 'Em segundo plano', tone: 'text-ok-soft' }
  if (isFailedRound(session) && session.display_state === 'waiting') return { label: 'Erro', tone: 'text-diff-del-fg' }
  if (waitsForYou(session)) return { label: hasRequest(session) ? 'Espera você' : session.interrupted ? 'Interrompida' : 'Resposta nova', tone: 'text-secondary-soft' }
  if (session.interrupted) return { label: 'Interrompida', tone: 'text-fg-muted' }
  if (session.unread) return { label: 'Não lida', tone: 'text-info-soft' }
  return null
})
const statusHint = computed(() => {
  const attention = isWorking(props.session) ? attentionActivity(props.session, now.value / 1000) : null
  const reason = waitsForYou(props.session) ? waitingReason(props.session) : attention?.text ?? null
  return reason ? `${reason}, ${lastInteraction.value}` : lastInteraction.value
})
const markTitle = computed(() => markChipText(props.session, new Date(now.value)) ?? undefined)
const until = computed(() =>
  props.session.mark === 'on_hold' && props.session.mark_until ? untilShort(props.session.mark_until, new Date(now.value)) : null,
)
const menuAt = ref<{ x: number; y: number } | null>(null)
const labelHint = computed(() => {
  const names = (props.session.label_ids ?? []).flatMap((id) => labels.byId(id)?.slug ?? [])
  return names.length ? `Etiquetas: ${names.join(', ')}` : null
})
const compactDetails = computed(() => {
  const verdict = shownVerdict(props.session)
  const details = [
    props.automationRun ? CHAT_KIND_AUTOMATION : null, labelHint.value, markTitle.value, props.session.priority ? 'Prioridade' : null,
    verdict ? CLOSURE_LABELS[verdict] : null, !props.hideProject ? project.value?.name : null,
    worktree.value, props.session.orchestration_role === 'worker' ? WORKER_LABEL : null,
  ].filter(Boolean)
  return details.length > 1 || until.value ? details.join(', ') : null
})
const rowClass = computed(() =>
  props.nested ? sidebarNestedItemClass(active.value, prominent.value) : sidebarItemClass(active.value),
)
// What is new gets the strong color and a medium weight; the rest takes the dimmer color of the row.
const titleClass = computed(() => [
  'min-w-0 grow truncate',
  props.nested ? 'text-[0.78125rem]' : 'text-[0.8125rem]',
  props.session.unread ? 'font-medium text-fg' : '',
])
</script>

<template>
  <RouterLink
    :to="target"
    :class="[rowClass, 'sidebar-session-row min-w-0 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-primary']"
    :aria-current="active ? 'page' : undefined"
    @contextmenu.prevent="menuAt = contextPoint($event)"
  >
    <span class="flex h-5 shrink-0 items-center"><DisplayStateIcon :display="session.display_state" :size="nested ? 10 : 11" :quiet="isQuietSession(session)" :failed="isFailedRound(session)" /></span>
    <span data-test="row-line" class="flex min-h-5 min-w-0 flex-1 items-center gap-1" :class="{ 'collapsible-details': compactDetails }">
      <span data-test="row-title" :title="sessionTitle(session)" :class="titleClass">{{ sessionTitle(session) }}</span>
      <span v-if="automationRun" data-test="row-automation-run" role="img" :title="CHAT_KIND_AUTOMATION" :aria-label="CHAT_KIND_AUTOMATION" class="row-detail shrink-0 text-fg-muted">
        <AutomationCalendarIcon />
      </span>
      <span v-if="labelHint" data-test="row-labels" role="img" :title="labelHint" :aria-label="labelHint" class="row-detail shrink-0 text-fg-muted">
        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <path d="M3 4v6l10 10 7-7L10 3H4a1 1 0 0 0-1 1Z" /><path d="M7.5 7.5h.01" />
        </svg>
      </span>
      <span v-if="until" data-test="row-until" class="row-detail shrink-0 font-mono text-[0.6875rem] text-fg-subtle">{{ until }}</span>
      <span v-if="session.mark" data-test="row-mark" role="img" :title="markTitle" :aria-label="markLabels[session.mark]" class="row-detail shrink-0 text-fg-subtle"><MarkIcon :mark="session.mark" /></span>
      <span v-if="session.priority" data-test="row-priority" role="img" title="Prioridade" aria-label="Prioridade" class="row-detail shrink-0 text-fg-muted"><MarkIcon mark="priority" /></span>
      <ClosureBadge :session="session" class="row-detail" compact />
      <CronBadge :session="session" class="row-detail" compact />
      <span v-if="project && !hideProject" data-test="row-project" :title="project.name" class="row-detail inline-flex shrink-0"><ProjectMark :project-id="project.id" :size="16" /><span class="sr-only">{{ project.name }}</span></span>
      <span v-if="worktree" data-test="row-worktree" :title="worktree" :aria-label="worktree" class="row-detail shrink-0 text-fg-muted">
        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <rect x="3" y="3" width="7" height="7" rx="1" /><rect x="14" y="14" width="7" height="7" rx="1" /><path d="M6.5 10v4a3 3 0 0 0 3 3H14" />
        </svg>
      </span>
      <span v-if="session.orchestration_role === 'worker'" data-test="row-worker" role="img" :title="WORKER_LABEL" :aria-label="WORKER_LABEL" class="row-detail shrink-0 text-fg-muted">
        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <rect x="4" y="3" width="6" height="6" rx="1" /><rect x="14" y="3" width="6" height="6" rx="1" /><rect x="9" y="15" width="6" height="6" rx="1" /><path d="M7 9v2a2 2 0 0 0 2 2h6a2 2 0 0 0 2-2V9" /><path d="M12 13v2" />
        </svg>
      </span>
      <span v-if="compactDetails" data-test="row-details" role="img" :title="compactDetails" :aria-label="compactDetails" class="detail-summary hidden shrink-0 text-fg-muted">
        <svg width="12" height="12" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
          <circle cx="5" cy="12" r="1.8" /><circle cx="12" cy="12" r="1.8" /><circle cx="19" cy="12" r="1.8" />
        </svg>
      </span>
      <span v-if="status" data-test="row-status" :title="statusHint" class="shrink-0 text-[0.6875rem] whitespace-nowrap" :class="status.tone">{{ status.label }}</span>
      <span v-else data-test="row-age" :title="lastInteraction" class="shrink-0 text-[0.6875rem] text-fg-subtle tabular-nums">{{ age }}</span>
    </span>
    <!-- Teleported to the body, so the row keeps a single root and the attributes its parents pass. -->
    <MarkPopover v-if="menuAt" :session="session" :x="menuAt.x" :y="menuAt.y" @close="menuAt = null" />
  </RouterLink>
</template>

<style scoped>
.sidebar-session-row { container-type: inline-size; }
@container (max-width: 245px) {
  .collapsible-details .row-detail { display: none; }
  .detail-summary { display: inline-flex; }
}
</style>
