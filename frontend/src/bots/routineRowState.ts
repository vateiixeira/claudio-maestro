import { computed, type ComputedRef } from 'vue'
import { useBotRoutinesStore } from '../stores/botRoutines'
import type { Bot } from '../types/api'
import type { TidyUpView } from '../types/botRoutines'
import { lookRowState, tidyRowState, type RoutineRowState } from './routines'

/**
 * The state of the two routine rows of a bot in the "Automações" group, shared by the rows and by the group (which keeps only the
 * failed ones when it is folded). The switches come from the bot (what the person set, as soon as it is saved); the rest from the
 * readings of the store, which may not have come yet. A look the person just asked for counts as running.
 */
export function useRoutineRowStates(bot: () => Bot): { look: ComputedRef<RoutineRowState | null>; tidy: ComputedRef<RoutineRowState | null> } {
  const store = useBotRoutinesStore()

  const look = computed(() => {
    const { id, look_around: setting } = bot()
    if (setting.on && store.looking.has(id)) return 'running'
    return lookRowState(setting, store.upNext[id] ?? null)
  })

  const tidy = computed(() => {
    const { id, tidy_up: setting } = bot()
    const read = store.tidy[id]
    const view: TidyUpView = read
      ? { ...read, setting }
      : { setting, last: null, running: false, turnedOff: null, error: null }
    return store.tidying.has(bot().id) && setting.on ? 'running' : tidyRowState(view)
  })

  return { look, tidy }
}
