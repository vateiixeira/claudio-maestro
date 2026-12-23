<script setup lang="ts">
import { computed, ref, useId } from 'vue'
import { RouterLink, useRouter } from 'vue-router'
import { fill } from '../../bots/texts'
import { nextAt, rowState } from '../../automations/rows'
import { automationRunRoute, automationsRoute } from '../../automations/routes'
import { DELETE, OPEN_ON_PAGE, PAUSE, PAUSE_NAMED, PAUSED, RESUME, RESUME_NAMED, RUN_NOW } from '../../automations/texts'
import { ROW_DELETING, ROW_FAILED, ROW_MORE, ROW_NEXT, ROW_RUNNING } from '../../automations/textsPanel'
import { nextAtAria, ranText, upcomingAt, upcomingShort } from '../../automations/when'
import { useAutomationToggle } from '../../automations/useAutomationToggle'
import { useAutomationsStore } from '../../stores/automations'
import type { Automation } from '../../types/automations'
import DisplayStateIcon from '../DisplayStateIcon.vue'
import GitHubWontFire from './GitHubWontFire.vue'
import MoreMenu from '../ui/MoreMenu.vue'

// One automation in the "Automações" group of a bot's panel (RA U 2.3, 2.4, 2.7). The icon is the state when there is one and the
// kind otherwise; the short next time sits at the end and gives its place to the actions on hover or focus. The facts a hover card
// would hold (the Maestro has none) are in the `title` and in the description for screen readers. Deleting is the group's: it asks.
const props = defineProps<{ automation: Automation; now: number; deleting: boolean }>()
const emit = defineEmits<{ delete: [] }>()

const router = useRouter()
const store = useAutomationsStore()
const descriptionId = useId()
const busy = ref(false)
const { busy: toggling, toggle: pauseOrResume } = useAutomationToggle()

const state = computed(() => rowState(props.automation))
const paused = computed(() => state.value === 'paused')
const next = computed(() => (props.deleting ? null : nextAt(props.automation, props.now)))
const blocked = computed(() => busy.value || props.deleting || toggling.value.has(props.automation.id))

const icon = computed(() => {
  if (props.deleting) return 'deleting'
  if (state.value) return state.value
  return props.automation.schedule === null ? 'events' : 'schedule'
})

const stateLabel = computed(() => {
  if (props.deleting) return ROW_DELETING
  if (state.value === 'failed') return ROW_FAILED
  if (state.value === 'running') return ROW_RUNNING
  return state.value === 'paused' ? PAUSED : null
})

/** "Próximo Hoje às 18:30, Todo dia às 18:30", or the schedule alone when nothing is coming. */
const whenFact = computed(() => {
  const { schedule } = props.automation
  if (next.value === null) return schedule
  const at = `${ROW_NEXT} ${upcomingAt(next.value, props.now)}`
  return schedule ? `${at}, ${schedule}` : at
})

/** "Rodou 09:15": only for one that is on and whose last run went well. */
const ranFact = computed(() => {
  const { enabled, lastRun } = props.automation
  if (!enabled || lastRun?.status !== 'completed') return null
  return ranText(lastRun.dispatchedAt ?? lastRun.startedAt ?? lastRun.createdAt, props.now)
})

const description = computed(() => {
  if (props.deleting) return ROW_DELETING
  return [stateLabel.value, whenFact.value, ranFact.value].filter(Boolean).join('. ')
})

const ariaName = computed(() => [
  props.automation.name,
  stateLabel.value,
  next.value === null ? null : nextAtAria(next.value, props.now),
].filter(Boolean).join(', '))

/** A failed row goes straight to the run that failed. */
const target = computed(() => {
  const { lastRun, id } = props.automation
  return state.value === 'failed' && lastRun ? automationRunRoute(lastRun.id) : automationsRoute({ automation: id })
})

const menuItems = computed(() => [
  { id: 'run', label: RUN_NOW, disabled: blocked.value },
  { id: 'toggle', label: props.automation.enabled ? PAUSE : RESUME, disabled: blocked.value },
  { id: 'open', label: OPEN_ON_PAGE },
  { id: 'delete', label: DELETE, danger: true, disabled: props.deleting },
])

/** Runs an action of the store (it says why on the notice bar when it fails) with the buttons off meanwhile. */
async function whileBusy(action: () => Promise<boolean>): Promise<void> {
  if (blocked.value) return
  busy.value = true
  try {
    await action()
  } finally {
    busy.value = false
  }
}

async function toggle(): Promise<void> {
  if (!blocked.value) await pauseOrResume(props.automation)
}

function onMenu(id: string): void {
  if (id === 'run') void whileBusy(() => store.runNow(props.automation.id))
  else if (id === 'toggle') void toggle()
  else if (id === 'open') void router.push(automationsRoute({ automation: props.automation.id }))
  else if (id === 'delete') emit('delete')
}
</script>

<template>
  <li
    data-test="automation-row"
    :data-id="automation.id"
    :data-state="deleting ? 'deleting' : (state ?? undefined)"
    :title="description || undefined"
    class="group relative flex min-h-8 items-center gap-2 rounded-md px-1.5 text-sm pointer-coarse:min-h-11 hover:bg-card focus-within:bg-card"
    :class="paused ? 'opacity-60' : ''"
  >
    <span
      data-test="automation-icon"
      :data-icon="icon"
      class="flex size-4 shrink-0 items-center justify-center"
      :class="icon === 'failed' ? 'text-diff-del-fg' : 'text-fg-subtle'"
      aria-hidden="true"
    >
      <DisplayStateIcon v-if="icon === 'running' || icon === 'deleting'" display="running" :size="14" />
      <svg v-else-if="icon === 'failed'" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9" /><path d="m15 9-6 6M9 9l6 6" /></svg>
      <svg v-else-if="icon === 'paused'" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 6v12M15 6v12" /></svg>
      <svg v-else-if="icon === 'events'" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M13 2 4 14h7l-1 8 9-12h-7l1-8z" /></svg>
      <svg v-else width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="18" rx="2" /><path d="M16 2v4M8 2v4M3 10h18" /></svg>
    </span>

    <div class="min-w-0 grow py-1">
      <RouterLink
        :to="target"
        data-test="automation-name"
        :aria-label="ariaName"
        :aria-describedby="description ? descriptionId : undefined"
        class="block truncate rounded-sm text-fg no-underline hover:underline focus-visible:outline-2 focus-visible:outline-primary"
      >{{ automation.name }}</RouterLink>
      <GitHubWontFire :automation="automation" />
    </div>
    <span v-if="description" :id="descriptionId" data-test="automation-description" class="sr-only">{{ description }}</span>

    <span v-if="deleting" data-test="automation-deleting" class="shrink-0 text-xs text-fg-subtle">{{ ROW_DELETING }}</span>
    <span
      v-else-if="next !== null"
      data-test="automation-next"
      class="shrink-0 text-xs tabular-nums text-fg-subtle group-hover:invisible group-focus-within:invisible group-has-[[aria-expanded=true]]:invisible"
    >{{ upcomingShort(next, now) }}</span>

    <span
      data-test="automation-actions"
      class="absolute top-0.5 right-1 flex items-center gap-0.5 rounded-md bg-card opacity-0 pointer-coarse:static pointer-coarse:translate-y-0 pointer-coarse:bg-transparent pointer-coarse:opacity-100 group-hover:opacity-100 group-focus-within:opacity-100 group-has-[[aria-expanded=true]]:opacity-100"
    >
      <button
        type="button"
        data-test="automation-toggle"
        :disabled="blocked"
        :aria-label="fill(automation.enabled ? PAUSE_NAMED : RESUME_NAMED, { name: automation.name })"
        :title="automation.enabled ? PAUSE : RESUME"
        class="inline-flex size-7 pointer-coarse:size-11 cursor-pointer items-center justify-center rounded-lg border-0 bg-transparent p-0 text-fg-subtle hover:bg-elevated hover:text-fg focus-visible:outline-2 focus-visible:outline-primary disabled:cursor-default disabled:opacity-50"
        @click="toggle"
      >
        <svg v-if="automation.enabled" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 6v12M15 6v12" /></svg>
        <svg v-else width="14" height="14" viewBox="0 0 24 24" fill="currentColor" stroke="currentColor" stroke-width="2" stroke-linejoin="round" aria-hidden="true"><path d="M7 5v14l12-7z" /></svg>
      </button>
      <MoreMenu :label="ROW_MORE" :items="menuItems" @select="onMenu" />
    </span>
  </li>
</template>
