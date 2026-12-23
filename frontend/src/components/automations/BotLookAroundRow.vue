<script setup lang="ts">
import { computed, ref, useId } from 'vue'
import { RouterLink, useRouter } from 'vue-router'
import { fill } from '../../bots/texts'
import { botSettingsRoute } from '../../bots/routes'
import { useRoutineRowStates } from '../../bots/routineRowState'
import { everyText } from '../../bots/routines'
import { LOOK_SETTINGS, ROW_DUE_NOW, ROW_LOOK_FIRST, ROW_RUNS_EVERY } from '../../bots/textsRoutineRows'
import { LOOKING, LOOK_AROUND, LOOK_NOW } from '../../bots/textsRoutines'
import { PAUSE, PAUSED, RESUME, RESUME_NAMED } from '../../automations/texts'
import { ROW_FAILED, ROW_MORE, ROW_NEXT } from '../../automations/textsPanel'
import { ranText, upcomingAt, upcomingShort } from '../../automations/when'
import { useBotRoutinesStore } from '../../stores/botRoutines'
import type { Bot } from '../../types/api'
import DisplayStateIcon from '../DisplayStateIcon.vue'
import MoreMenu from '../ui/MoreMenu.vue'

// The Look around in the "Automações" group of a bot's panel (RA U 2.9, K 9.4): an eye, the name, the next look at the end and, on
// hover, "Olhar agora" (or "Retomar" when it is off). It is always there, even off (then dimmed), and does not count in "Todas as N
// automações". The facts are in the `title` and in the description for screen readers.
const props = defineProps<{ bot: Bot; now: number }>()

const router = useRouter()
const store = useBotRoutinesStore()
const descriptionId = useId()
const busy = ref(false)
const { look: state } = useRoutineRowStates(() => props.bot)

const on = computed(() => props.bot.look_around.on)
const paused = computed(() => state.value === 'paused')
const running = computed(() => state.value === 'running')
const upNext = computed(() => store.upNext[props.bot.id] ?? null)
const nextAt = computed(() => upNext.value?.state.nextAt)
const lastLookedAt = computed(() => upNext.value?.state.lastLookedAt)
const dueNow = computed(() => on.value && upNext.value?.state.dueNow === true)
const settingsTarget = computed(() => botSettingsRoute(props.bot.id, 'look-around'))
/** A look is not asked for while one runs, or while the whole bot is paused. */
const cannotLook = computed(() => busy.value || running.value || props.bot.paused)

const stateLabel = computed(() => {
  if (state.value === 'failed') return ROW_FAILED
  if (state.value === 'running') return LOOKING
  return state.value === 'paused' ? PAUSED : null
})

/** At the end of the row: "Na hora de olhar", or the short next time. Nothing while off, running or failed. */
const endText = computed(() => {
  if (state.value !== null) return null
  if (dueNow.value) return ROW_DUE_NOW
  return nextAt.value === undefined ? null : upcomingShort(nextAt.value, props.now)
})

/** "Próximo Hoje às 12h · dias úteis, ...", or how often it runs; before the first look, what it waits for. */
const whenFact = computed(() => {
  const every = everyText(props.bot.look_around)
  if (nextAt.value !== undefined) return `${ROW_NEXT} ${upcomingAt(nextAt.value, props.now)}, ${every}`
  if (lastLookedAt.value === undefined && on.value) return fill(ROW_LOOK_FIRST, { every })
  return fill(ROW_RUNS_EVERY, { every })
})

const ranFact = computed(() => (on.value && lastLookedAt.value !== undefined ? ranText(lastLookedAt.value, props.now) : null))

const description = computed(() => {
  const error = state.value === 'failed' ? upNext.value?.state.error : null
  return [stateLabel.value, error, dueNow.value && state.value === null ? ROW_DUE_NOW : null, whenFact.value, ranFact.value].filter(Boolean).join('. ')
})

const ariaName = computed(() => [LOOK_AROUND, stateLabel.value].filter(Boolean).join(', '))
const primaryLabel = computed(() => {
  if (!on.value) return fill(RESUME_NAMED, { name: LOOK_AROUND })
  return running.value ? LOOKING : LOOK_NOW
})

const menuItems = computed(() => [
  { id: 'look', label: LOOK_NOW, disabled: cannotLook.value || !on.value },
  { id: 'toggle', label: on.value ? PAUSE : RESUME, disabled: busy.value },
  { id: 'settings', label: LOOK_SETTINGS },
])

/** Runs an action of the store (it says why on the notice bar when it refuses) with the buttons off meanwhile. */
async function whileBusy(action: () => Promise<boolean>): Promise<void> {
  if (busy.value) return
  busy.value = true
  try {
    await action()
  } finally {
    busy.value = false
  }
}

const look = () => whileBusy(() => store.lookNow(props.bot.id))
const toggle = () => whileBusy(() => store.setLookAround(props.bot.id, { on: !on.value }))
const primary = () => (on.value ? look() : toggle())

function onMenu(id: string): void {
  if (id === 'look') void look()
  else if (id === 'toggle') void toggle()
  else if (id === 'settings') void router.push(settingsTarget.value)
}
</script>

<template>
  <li
    data-test="look-row"
    :data-state="state ?? undefined"
    :title="description"
    class="group relative flex min-h-8 items-center gap-2 rounded-md px-1.5 text-sm pointer-coarse:min-h-11 hover:bg-card focus-within:bg-card"
    :class="paused ? 'opacity-60' : ''"
  >
    <span
      data-test="routine-icon"
      :data-icon="running ? 'running' : 'eye'"
      class="flex size-4 shrink-0 items-center justify-center"
      :class="state === 'failed' ? 'text-diff-del-fg' : 'text-fg-subtle'"
      aria-hidden="true"
    >
      <DisplayStateIcon v-if="running" display="running" :size="14" />
      <svg v-else width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12Z" /><circle cx="12" cy="12" r="3" /></svg>
    </span>

    <RouterLink
      :to="settingsTarget"
      data-test="look-name"
      :aria-label="ariaName"
      :aria-describedby="descriptionId"
      class="min-w-0 grow truncate rounded-sm text-fg no-underline hover:underline focus-visible:outline-2 focus-visible:outline-primary"
    >{{ LOOK_AROUND }}</RouterLink>
    <span :id="descriptionId" data-test="routine-description" class="sr-only">{{ description }}</span>

    <span
      v-if="endText !== null"
      data-test="routine-next"
      class="shrink-0 text-xs tabular-nums text-fg-subtle group-hover:invisible group-focus-within:invisible group-has-[[aria-expanded=true]]:invisible"
    >{{ endText }}</span>

    <span
      data-test="routine-actions"
      class="absolute top-1/2 right-1 flex -translate-y-1/2 items-center gap-0.5 rounded-md bg-card opacity-0 pointer-coarse:static pointer-coarse:translate-y-0 pointer-coarse:bg-transparent pointer-coarse:opacity-100 group-hover:opacity-100 group-focus-within:opacity-100 group-has-[[aria-expanded=true]]:opacity-100"
    >
      <button
        type="button"
        data-test="routine-primary"
        :disabled="on ? cannotLook : busy"
        :aria-label="primaryLabel"
        :title="primaryLabel"
        class="inline-flex size-7 pointer-coarse:size-11 cursor-pointer items-center justify-center rounded-lg border-0 bg-transparent p-0 text-fg-subtle hover:bg-elevated hover:text-fg focus-visible:outline-2 focus-visible:outline-primary disabled:cursor-default disabled:opacity-50"
        @click="primary"
      >
        <DisplayStateIcon v-if="on && running" display="running" :size="14" />
        <svg v-else-if="on" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 12a9 9 0 0 1-15.5 6.2M3 12A9 9 0 0 1 18.5 5.8" /><path d="M18.5 2v3.8h-3.8M5.5 22v-3.8h3.8" /></svg>
        <svg v-else width="14" height="14" viewBox="0 0 24 24" fill="currentColor" stroke="currentColor" stroke-width="2" stroke-linejoin="round" aria-hidden="true"><path d="M7 5v14l12-7z" /></svg>
      </button>
      <MoreMenu :label="ROW_MORE" :items="menuItems" @select="onMenu" />
    </span>
  </li>
</template>
