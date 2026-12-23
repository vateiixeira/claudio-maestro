<script setup lang="ts">
import { computed, ref } from 'vue'
import { RouterLink, type RouteLocationRaw } from 'vue-router'
import DisplayStateIcon from '../DisplayStateIcon.vue'
import MarkIcon from '../MarkIcon.vue'
import ConfirmDialog from '../ConfirmDialog.vue'
import MarkPopover from '../marks/MarkPopover.vue'
import { contextPoint } from '../marks/menuPoint'
import { finishWithUndo, markWithUndo } from '../marks/undo'
import BotTag from '../bots/BotTag.vue'
import ClosureBadge from '../ClosureBadge.vue'
import CronBadge from '../CronBadge.vue'
import GroupTag from '../groups/GroupTag.vue'
import LabelBadges from '../labels/LabelBadges.vue'
import WorktreeLabel from '../git/WorktreeLabel.vue'
import PlanSegments from './PlanSegments.vue'
import ProjectTag from './ProjectTag.vue'
import MoreMenu, { type MoreMenuItem } from '../ui/MoreMenu.vue'
import { errorMessage, markSessionSeen } from '../../api/http'
import { botRoute } from '../../bots/routes'
import { isDiscarded, markChipText, markLabels } from '../../conversation/marks'
import { waitingReason } from '../../conversationList'
import { isFailedRound, waitsForYou } from '../../conversation/needsYou'
import { attentionActivity } from '../../conversation/rowActivity'
import { useMinuteClock } from '../../minuteClock'
import { formatActivity } from '../../format'
import { planPosition, planStopped, planVisible } from '../plan/planText'
import { displayStateLabel } from '../../sessionState'
import { repoLabel, useGitStore } from '../../stores/git'
import { useTerminalStore } from '../../stores/terminal'
import { sessionTitle } from '../../sessionTitle'
import type { Session } from '../../types/api'
import { worktreeLabel } from '../../worktree'

// One conversation in a list. The columns follow the width of the row itself, not of the window: a narrow pane stacks them.
// `inbox` adds "Marcar como lida"; `discardable` adds "Descartar" (or "Restaurar", on a discarded one).
// `to` replaces the link's destination (still a link, so middle-click opens a tab); `active` marks the open row.
// `focused` is the keyboard cursor of a list (same look as `active`, with the actions always shown). The `answer` slot is a
// block of the row's own below the columns; the `status` slot takes the place of the waiting reason.
const props = withDefaults(
  defineProps<{ session: Session; variant?: 'inbox' | 'list'; to?: RouteLocationRaw; active?: boolean; focused?: boolean; discardable?: boolean; projectContextId?: number }>(),
  { variant: 'list', discardable: false },
)
// A bot's conversation opens on the bot's page, and the bot takes the place of the project.
const target = computed<RouteLocationRaw>(() => {
  if (props.to) return props.to
  const bot = props.session.bot
  return bot ? botRoute(bot.id, props.session.session_id) : { name: 'session', params: { id: props.session.session_id } }
})
const emit = defineEmits<{ error: [message: string] }>()

const git = useGitStore()
const terminal = useTerminalStore()

const repo = computed(() => git.reposFor(props.session.project_id)[0])
const worktree = computed(() => worktreeLabel(props.session))
const finished = computed(() => props.session.display_state === 'finished')
const planShown = computed(() => planVisible(props.session))
const branchText = computed(() => worktree.value ?? (repo.value ? repoLabel(repo.value) : null))
const reason = computed(() => waitingReason(props.session))
const wantsYou = computed(() => waitsForYou(props.session))
const failed = computed(() => isFailedRound(props.session))
const now = useMinuteClock()
// A session that looks stalled, a long command, or what runs in the background after the turn.
const attention = computed(() => attentionActivity(props.session, now.value / 1000))
const projectLayout = computed(() => props.projectContextId != null)
const sameProjectContext = computed(() => props.projectContextId === props.session.project_id)
// The waiting reason is text on the row (`waiting-reason`), so the hidden state only names the state.
const srState = computed(() => displayStateLabel(props.session))
// The link's stretched ::after covers the badge, so the badge's own title never shows: repeat it on the link.
const planTitle = computed(() => (planShown.value ? planPosition(props.session.plan!) : undefined))
const busy = ref(false)
const confirming = ref(false)
const root = ref<HTMLElement | null>(null)
const menuAt = ref<{ x: number; y: number } | null>(null)
// Same reason for the mark's note ("Bloqueada: ..."): its icon sits under the link's ::after.
const markTitle = computed(() => markChipText(props.session, new Date()) ?? undefined)
const linkTitle = computed(() => [markTitle.value, planTitle.value].filter(Boolean).join(', ') || undefined)

async function run(action: () => Promise<unknown>) {
  if (busy.value) return
  busy.value = true
  try {
    await action()
  } catch (e) {
    emit('error', errorMessage(e))
  } finally {
    busy.value = false
  }
}
// Everything here can be taken back, so it is done at once with "Desfazer". Only a command running in the terminal asks first.
function finish() {
  if (terminal.sessions[props.session.session_id]?.busy) confirming.value = true
  else void run(() => finishWithUndo(props.session, true))
}
function confirmFinish() {
  confirming.value = false
  void run(() => finishWithUndo(props.session, true))
}
const reopen = () => run(() => finishWithUndo(props.session, false))
const markRead = () => run(() => markSessionSeen(props.session.session_id))
const discarded = computed(() => isDiscarded(props.session))
const discard = () => run(() => markWithUndo(props.session, 'discarded'))
const restore = () => run(() => markWithUndo(props.session, null))

// Without a mouse nothing hovers: the same actions, and the marks of the right click, sit behind one button.
const touchItems = computed<MoreMenuItem[]>(() => [
  ...(props.variant === 'inbox' && props.session.unread ? [{ id: 'read', label: 'Marcar como lida' }] : []),
  finished.value ? { id: 'reopen', label: 'Reabrir' } : { id: 'finish', label: 'Finalizar' },
  ...(props.discardable ? [discarded.value ? { id: 'restore', label: 'Restaurar' } : { id: 'discard', label: 'Descartar' }] : []),
  { id: 'mark', label: 'Marcar…' },
])
function onTouchItem(id: string) {
  if (id === 'read') void markRead()
  else if (id === 'reopen') void reopen()
  else if (id === 'finish') finish()
  else if (id === 'restore') void restore()
  else if (id === 'discard') void discard()
  else {
    const box = root.value?.getBoundingClientRect()
    menuAt.value = { x: (box?.right ?? 0) - 256, y: (box?.top ?? 0) + 44 }
  }
}
const action = 'h-8 rounded-md px-2 text-xs text-fg-muted hover:bg-elevated hover:text-fg disabled:opacity-40'
</script>

<template>
  <div
    ref="root"
    data-test="conversation-row"
    :data-unread="String(session.unread)"
    :data-active="active ? 'true' : undefined"
    :data-focused="focused ? 'true' : undefined"
    @contextmenu.prevent="menuAt = contextPoint($event)"
    class="group @container relative border-b border-line hover:bg-card focus-within:bg-card"
    :class="active || focused ? 'bg-card shadow-[inset_2px_0_0_var(--color-primary)]' : ''"
  >
    <div
      data-test="row-grid"
      class="grid min-h-[3.375rem] grid-cols-[0.875rem_minmax(0,1fr)_auto] items-start gap-x-3 gap-y-1 px-2.5 py-2.5 [@media(hover:none)]:pr-12 @2xl:py-2"
      :class="projectLayout
        ? '@2xl:grid-cols-[0.875rem_minmax(0,1fr)_10rem_4.25rem] @4xl:grid-cols-[0.875rem_minmax(0,1fr)_15.5rem_4.25rem] @4xl:gap-x-4'
        : '@2xl:grid-cols-[0.875rem_minmax(0,1fr)_8.5rem_8.5rem_4.25rem] @2xl:items-center @4xl:grid-cols-[0.875rem_minmax(0,1fr)_12rem_11rem_4.25rem] @4xl:gap-x-4'"
    >
      <DisplayStateIcon :display="session.display_state" :quiet="!wantsYou" :failed="failed" class="mt-1" :class="projectLayout ? '' : '@2xl:mt-0'" />
      <!-- Not positioned, so the link's stretched ::after still covers the whole row (overflow-hidden only clips descendants whose containing block is inside it, and the ::after's is the row). -->
      <div data-test="row-title" class="flex min-w-0 flex-col gap-1 overflow-hidden">
        <div class="flex min-w-0 items-start gap-1.5 @2xl:items-center">
          <span v-if="session.mark" data-test="row-mark" role="img" :aria-label="markLabels[session.mark]" class="mt-0.5 shrink-0 text-fg-subtle @2xl:mt-0"><MarkIcon :mark="session.mark" /></span>
          <span v-if="session.priority" data-test="row-priority" role="img" title="Prioridade" aria-label="Prioridade" class="mt-0.5 shrink-0 text-fg-muted @2xl:mt-0"><MarkIcon mark="priority" /></span>
          <RouterLink
            data-test="row-link"
            :to="target"
            :aria-current="active ? 'true' : undefined"
            :title="linkTitle"
            class="line-clamp-2 min-w-0 text-sm no-underline after:absolute after:inset-0 focus-visible:outline-none! focus-visible:after:ring-2 focus-visible:after:ring-primary focus-visible:after:ring-inset @2xl:block @2xl:truncate"
            :class="[finished ? 'text-fg-muted' : 'text-fg', session.unread || projectLayout ? 'font-medium' : 'font-normal']"
          >{{ sessionTitle(session) }}</RouterLink>
        </div>
        <div data-test="row-details" class="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1 text-xs empty:hidden">
          <span
            v-if="session.digest_short"
            data-test="row-digest"
            class="min-w-0 basis-full truncate text-fg-muted" :class="projectLayout ? 'text-[0.8125rem]' : 'text-xs'"
          >{{ session.digest_short }}</span>
          <GroupTag :group-id="session.group_id" />
          <LabelBadges :ids="session.label_ids" />
          <span v-if="projectLayout && worktree" data-test="row-branch" class="flex min-w-0 max-w-full text-fg-subtle">
            <WorktreeLabel :text="worktree" muted />
          </span>
          <BotTag v-if="projectLayout && session.bot" :bot="session.bot" />
          <ProjectTag v-else-if="projectLayout && !sameProjectContext" :project-id="session.project_id" :branch="branchText" />
        </div>
      </div>
      <span class="sr-only">{{ srState }}{{ session.unread ? ', com novidade' : '' }}</span>
      <!-- Narrow: what it waits for and the project share one line under the title. Wide: `contents` hands each its column. -->
      <div data-test="row-meta" class="col-span-2 col-start-2 row-start-2 flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1 @2xl:contents">
        <div
          data-test="row-situation"
          class="flex min-w-0 max-w-full flex-wrap items-center gap-x-1.5 gap-y-1 empty:hidden @2xl:empty:flex"
          :class="projectLayout ? 'self-start pt-0.5 @2xl:justify-end' : ''"
        >
          <PlanSegments v-if="planShown && session.plan" :plan="session.plan" :stopped="planStopped(session)" />
          <span v-if="session.plan_done" data-test="row-plan-done" class="shrink-0 rounded-full border border-ok/40 px-1.5 text-xs text-ok-soft">Plano concluído</span>
          <ClosureBadge :session="session" />
          <CronBadge :session="session" />
          <span
            v-if="attention"
            data-test="row-attention"
            :data-kind="attention.kind"
            :title="attention.title"
            class="min-w-0 max-w-full truncate text-xs"
            :class="attention.kind === 'stalled' ? 'text-warning-soft' : 'text-fg-muted'"
          >{{ attention.text }}</span>
          <slot name="status">
            <span v-if="reason" data-test="waiting-reason" class="min-w-0 max-w-full truncate text-xs" :class="wantsYou ? 'text-secondary-soft' : failed ? 'text-diff-del-fg' : 'text-fg-muted'">{{ reason }}</span>
          </slot>
        </div>
        <!-- Kept even when empty, so the columns line up from row to row. The actions float over the right end instead of taking room from them. -->
        <span
          v-if="!projectLayout"
          data-test="row-project"
          class="flex min-w-0 max-w-full"
        ><BotTag v-if="session.bot" :bot="session.bot" /><ProjectTag v-else class="@max-2xl:flex-row @max-2xl:items-center @max-2xl:gap-2 @max-2xl:[&>:first-child]:max-w-[70%] @max-2xl:[&>:first-child]:shrink-0" :project-id="session.project_id" :branch="branchText" /></span>
      </div>
      <span
        data-test="row-activity"
        class="col-start-3 row-start-1 pt-0.5 text-right text-xs whitespace-nowrap text-fg-subtle tabular-nums @2xl:col-start-auto @2xl:row-start-auto"
        :class="projectLayout ? '' : '@2xl:pt-0'"
      >{{ formatActivity(session.last_activity_at) }}</span>
    </div>
    <div v-if="$slots.answer" data-test="row-answer" class="relative z-10 px-2.5 pb-3 pl-9"><slot name="answer" /></div>
    <div
      data-test="row-actions"
      class="absolute top-1.5 right-2 z-10 flex items-center gap-1 rounded-md bg-card pl-2 group-hover:opacity-100 group-hover:pointer-events-auto group-focus-within:opacity-100 group-focus-within:pointer-events-auto focus-within:opacity-100 focus-within:pointer-events-auto [@media(hover:none)]:hidden"
      :class="focused ? 'opacity-100 pointer-events-auto' : 'opacity-0 pointer-events-none'"
    >
      <button
        v-if="variant === 'inbox' && session.unread"
        type="button"
        data-test="row-mark-read"
        :class="action"
        :disabled="busy"
        :aria-label="`Marcar ${session.title} como lida`"
        @click="markRead"
      >Marcar como lida</button>
      <button
        v-if="discardable && discarded"
        type="button"
        data-test="row-restore"
        :class="action"
        :disabled="busy"
        :aria-label="`Restaurar ${session.title}`"
        @click="restore"
      >Restaurar</button>
      <button
        v-else-if="discardable"
        type="button"
        data-test="row-discard"
        :class="action"
        :disabled="busy"
        :aria-label="`Descartar ${session.title}`"
        @click="discard"
      >Descartar</button>
      <button
        v-if="finished"
        type="button"
        data-test="row-reopen"
        :class="action"
        :disabled="busy"
        :aria-label="`Reabrir ${session.title}`"
        @click="reopen"
      >Reabrir</button>
      <button
        v-else
        type="button"
        data-test="row-finish"
        :class="action"
        :disabled="busy"
        :aria-label="`Finalizar ${session.title}`"
        @click="finish"
      >Finalizar</button>
    </div>
    <span class="absolute top-0 right-0 z-10 hidden [@media(hover:none)]:flex">
      <MoreMenu data-test="row-menu" :label="`Mais ações de ${session.title}`" :items="touchItems" @select="onTouchItem" />
    </span>
    <MarkPopover v-if="menuAt" :session="session" :x="menuAt.x" :y="menuAt.y" @close="menuAt = null" />
    <!-- Out of the row: a container of size would hold a fixed box inside itself. -->
    <Teleport v-if="confirming" to="body">
      <ConfirmDialog title="Finalizar com o terminal rodando?" confirm-label="Finalizar" tone="warn" @cancel="confirming = false" @confirm="confirmFinish">
        <p class="m-0 text-sm text-fg-muted">Há um comando rodando no terminal desta conversa. Finalizar encerra o terminal e o comando.</p>
      </ConfirmDialog>
    </Teleport>
  </div>
</template>
