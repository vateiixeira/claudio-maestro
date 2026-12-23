<script setup lang="ts">
import { computed, ref, useId } from 'vue'
import { RouterLink, useRouter } from 'vue-router'
import { fill } from '../../bots/texts'
import { botSettingsRoute } from '../../bots/routes'
import { useRoutineRowStates } from '../../bots/routineRowState'
import { tidyRowFact } from '../../bots/routines'
import { TIDY_SETTINGS } from '../../bots/textsRoutineRows'
import { TIDYING, TIDY_MEMORY } from '../../bots/textsRoutines'
import { PAUSE, PAUSE_NAMED, PAUSED, RESUME, RESUME_NAMED } from '../../automations/texts'
import { ROW_FAILED, ROW_MORE } from '../../automations/textsPanel'
import { useBotRoutinesStore } from '../../stores/botRoutines'
import type { Bot } from '../../types/api'
import DisplayStateIcon from '../DisplayStateIcon.vue'
import MoreMenu from '../ui/MoreMenu.vue'

// The memory tidy-up in the "Automações" group of a bot's panel (RA U 2.9): a moon, the name, no time at the end (it runs at night,
// when the computer is awake) and the same actions as an automation: pause or resume, and the settings. It is always there, even off
// (then dimmed), and does not count in "Todas as N automações".
const props = defineProps<{ bot: Bot }>()

const router = useRouter()
const store = useBotRoutinesStore()
const descriptionId = useId()
const busy = ref(false)
const { tidy: state } = useRoutineRowStates(() => props.bot)

const on = computed(() => props.bot.tidy_up.on)
const paused = computed(() => state.value === 'paused')
const settingsTarget = computed(() => botSettingsRoute(props.bot.id, 'tidy-up'))

const stateLabel = computed(() => {
  if (state.value === 'failed') return ROW_FAILED
  if (state.value === 'running') return TIDYING
  return state.value === 'paused' ? PAUSED : null
})

/** "Falhou. <the error>" when the last one failed, then how often it runs. */
const description = computed(() => {
  const error = state.value === 'failed' ? store.tidy[props.bot.id]?.error : null
  return [stateLabel.value, error, tidyRowFact(props.bot.tidy_up.every)].filter(Boolean).join('. ')
})

const ariaName = computed(() => [TIDY_MEMORY, stateLabel.value].filter(Boolean).join(', '))
const toggleLabel = computed(() => fill(on.value ? PAUSE_NAMED : RESUME_NAMED, { name: TIDY_MEMORY }))

const menuItems = computed(() => [
  { id: 'toggle', label: on.value ? PAUSE : RESUME, disabled: busy.value },
  { id: 'settings', label: TIDY_SETTINGS },
])

/** Turns it on or off with the buttons off meanwhile; a refusal goes to the notice bar (the store) and the switch stays where it was. */
async function toggle(): Promise<void> {
  if (busy.value) return
  busy.value = true
  try {
    await store.setTidyUp(props.bot.id, { on: !on.value })
  } finally {
    busy.value = false
  }
}

function onMenu(id: string): void {
  if (id === 'toggle') void toggle()
  else if (id === 'settings') void router.push(settingsTarget.value)
}
</script>

<template>
  <li
    data-test="tidy-row"
    :data-state="state ?? undefined"
    :title="description"
    class="group relative flex min-h-8 items-center gap-2 rounded-md px-1.5 text-sm pointer-coarse:min-h-11 hover:bg-card focus-within:bg-card"
    :class="paused ? 'opacity-60' : ''"
  >
    <span
      data-test="routine-icon"
      :data-icon="state === 'running' ? 'running' : 'moon'"
      class="flex size-4 shrink-0 items-center justify-center"
      :class="state === 'failed' ? 'text-diff-del-fg' : 'text-fg-subtle'"
      aria-hidden="true"
    >
      <DisplayStateIcon v-if="state === 'running'" display="running" :size="14" />
      <svg v-else width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z" /></svg>
    </span>

    <RouterLink
      :to="settingsTarget"
      data-test="tidy-name"
      :aria-label="ariaName"
      :aria-describedby="descriptionId"
      class="min-w-0 grow truncate rounded-sm text-fg no-underline hover:underline focus-visible:outline-2 focus-visible:outline-primary"
    >{{ TIDY_MEMORY }}</RouterLink>
    <span :id="descriptionId" data-test="routine-description" class="sr-only">{{ description }}</span>

    <span
      data-test="routine-actions"
      class="absolute top-1/2 right-1 flex -translate-y-1/2 items-center gap-0.5 rounded-md bg-card opacity-0 pointer-coarse:static pointer-coarse:translate-y-0 pointer-coarse:bg-transparent pointer-coarse:opacity-100 group-hover:opacity-100 group-focus-within:opacity-100 group-has-[[aria-expanded=true]]:opacity-100"
    >
      <button
        type="button"
        data-test="routine-toggle"
        :disabled="busy"
        :aria-label="toggleLabel"
        :title="on ? PAUSE : RESUME"
        class="inline-flex size-7 pointer-coarse:size-11 cursor-pointer items-center justify-center rounded-lg border-0 bg-transparent p-0 text-fg-subtle hover:bg-elevated hover:text-fg focus-visible:outline-2 focus-visible:outline-primary disabled:cursor-default disabled:opacity-50"
        @click="toggle"
      >
        <svg v-if="on" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 6v12M15 6v12" /></svg>
        <svg v-else width="14" height="14" viewBox="0 0 24 24" fill="currentColor" stroke="currentColor" stroke-width="2" stroke-linejoin="round" aria-hidden="true"><path d="M7 5v14l12-7z" /></svg>
      </button>
      <MoreMenu :label="ROW_MORE" :items="menuItems" @select="onMenu" />
    </span>
  </li>
</template>
