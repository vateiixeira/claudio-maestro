<script setup lang="ts">
import GitHubWontFire from '../GitHubWontFire.vue'
import { computed } from 'vue'
import { fill } from '../../../bots/texts'
import { filterAutomations, groupAutomations, queryTooLong, type LastRunFilter, type StateFilter } from '../../../automations/listing'
import { DELETED_BOT, PAUSE_NAMED, RESUME_NAMED } from '../../../automations/texts'
import {
  COL_LAST_RUN, COL_NAME, COL_NEXT_RUN, COL_PROJECT, EMPTY_FILTERS, EMPTY_NONE, EMPTY_SEARCH, FILTER_BOT, FILTER_CLEAR, FILTER_ENABLED,
  FILTER_LAST_FAILED, FILTER_LAST_SUCCEEDED, FILTER_NEVER_RAN, FILTER_PAUSED, FILTER_STATE, GROUP_ACTIVE, GROUP_NEEDS_ATTENTION, GROUP_PAUSED,
  PAGE_SEARCH_TOO_LONG,
} from '../../../automations/textsPage'
import { useAutomationToggle } from '../../../automations/useAutomationToggle'
import { useBotsStore } from '../../../stores/bots'
import { useProjectsStore } from '../../../stores/projects'
import type { Automation } from '../../../types/automations'
import { useUrlFilter } from '../../../urlFilter'
import IconClose from '../../icons/IconClose.vue'
import { FILTER_FIELD, LINK } from '../../ui/buttonStyles'
import FilterChip from '../../ui/FilterChip.vue'
import GroupHeader from '../../ui/GroupHeader.vue'
import ToggleSwitch from '../../ui/ToggleSwitch.vue'
import AutomationOwner from '../AutomationOwner.vue'
import RunResultIcon from '../RunResultIcon.vue'
import { lastRunText, nextRunText, scheduleLine } from './display'

// The list of the automations of the global page (RA U 6.1): search, filters (both in the address) and the three groups.
// `bot` is the bot the visit came for (`?bot=`): the pill that removes it is `clear-bot`. `selected` is the one open beside it.
const props = defineProps<{ automations: Automation[]; now: number; bot: string | null; selected?: string | null }>()
const emit = defineEmits<{ open: [id: string]; 'clear-bot': [] }>()

const bots = useBotsStore()
const projects = useProjectsStore()

const names = {
  bot: (id: string) => bots.byId(id)?.name,
  project: (id: number) => projects.byId(id)?.name,
}
/** The name of the bot or project an automation runs on, for the search. */
function targetName(automation: Automation): string {
  if (automation.bot) return names.bot(automation.bot.botId) ?? ''
  return automation.projectId === null ? '' : names.project(automation.projectId) ?? ''
}

const STATES: Array<{ id: StateFilter; label: string }> = [
  { id: 'enabled', label: FILTER_ENABLED },
  { id: 'paused', label: FILTER_PAUSED },
]
const LAST_RUNS: Array<{ id: LastRunFilter; label: string }> = [
  { id: 'failed', label: FILTER_LAST_FAILED },
  { id: 'succeeded', label: FILTER_LAST_SUCCEEDED },
  { id: 'never', label: FILTER_NEVER_RAN },
]

const { busy, toggle } = useAutomationToggle()

const query = useUrlFilter('busca')
const stateParam = useUrlFilter('estado', '', (value) => STATES.some((item) => item.id === value))
const lastRunParam = useUrlFilter('ultima', '', (value) => LAST_RUNS.some((item) => item.id === value))
const state = computed<StateFilter | null>({ get: () => (stateParam.value || null) as StateFilter | null, set: (value) => { stateParam.value = value ?? '' } })
const lastRun = computed<LastRunFilter | null>({ get: () => (lastRunParam.value || null) as LastRunFilter | null, set: (value) => { lastRunParam.value = value ?? '' } })

const botName = computed(() => (props.bot ? names.bot(props.bot) ?? DELETED_BOT : ''))
const tooLong = computed(() => queryTooLong(query.value))
// A search that is too long does not filter, so it does not count as a filter.
const searching = computed(() => !tooLong.value && query.value.trim() !== '')
const clearable = computed(() => query.value !== '' || state.value !== null || lastRun.value !== null || props.bot !== null)

const shown = computed(() => filterAutomations(props.automations, { query: query.value, state: state.value, lastRun: lastRun.value, bot: props.bot, targetName }))
const groups = computed(() => {
  const found = groupAutomations(shown.value)
  return [
    { id: 'needs-attention', title: GROUP_NEEDS_ATTENTION, items: found.needsAttention },
    { id: 'active', title: GROUP_ACTIVE, items: found.active },
    { id: 'paused', title: GROUP_PAUSED, items: found.paused },
  ].filter((group) => group.items.length > 0)
})

const emptyText = computed(() => {
  if (props.automations.length === 0) return EMPTY_NONE
  // Only the search narrowed the list: the text says "search"; any other filter says "filters".
  const onlySearch = searching.value && state.value === null && lastRun.value === null && props.bot === null
  return onlySearch ? EMPTY_SEARCH : EMPTY_FILTERS
})

function pickState(id: StateFilter): void {
  state.value = state.value === id ? null : id
}
function pickLastRun(id: LastRunFilter): void {
  lastRun.value = lastRun.value === id ? null : id
}
function clear(): void {
  query.value = ''
  state.value = null
  lastRun.value = null
  if (props.bot !== null) emit('clear-bot')
}

/** Columns only where the list is wide; beside an open automation, and on a phone, each row stacks what it says. */
const COLUMNS = '@3xl:grid-cols-[minmax(0,2.4fr)_minmax(0,1.2fr)_minmax(0,1.1fr)_minmax(0,1.1fr)_auto]'
const SEARCH_HINT = 'Nome ou instruções'
const failed = (automation: Automation) => automation.lastRun?.status === 'dispatch_failed'
</script>

<template>
  <div class="@container flex min-w-0 flex-col gap-4" data-test="automation-list">
    <div class="flex flex-col gap-3">
      <div class="flex max-w-md flex-col gap-1">
        <label for="automation-search" class="text-[0.8125rem] text-fg-muted">Buscar</label>
        <input id="automation-search" v-model="query" name="automation-search" type="search" data-test="automation-search" :placeholder="SEARCH_HINT" :class="`${FILTER_FIELD} w-full`" />
      </div>
      <p v-if="tooLong" data-test="search-too-long" role="status" class="m-0 text-[0.8125rem] text-fg-muted">{{ PAGE_SEARCH_TOO_LONG }}</p>
      <div class="flex flex-wrap items-center gap-x-5 gap-y-2" data-test="automation-filters">
        <span v-if="bot !== null" class="inline-flex h-8 items-center gap-1 rounded-lg border border-primary bg-card pr-1 pl-3 text-[0.8125rem] text-fg pointer-coarse:h-11" data-test="filter-bot">
          <span>{{ fill(FILTER_BOT, { name: botName }) }}</span>
          <button type="button" data-test="filter-bot-remove" :aria-label="`${FILTER_CLEAR}: ${fill(FILTER_BOT, { name: botName })}`" class="inline-flex size-6 cursor-pointer items-center justify-center rounded-md border-0 bg-transparent p-0 text-fg-muted hover:bg-elevated hover:text-fg focus-visible:outline-2 focus-visible:outline-primary pointer-coarse:size-11" @click="emit('clear-bot')">
            <IconClose :size="13" />
          </button>
        </span>
        <div class="flex flex-wrap items-center gap-2" role="group" :aria-label="FILTER_STATE">
          <span class="text-[0.8125rem] text-fg-muted">{{ FILTER_STATE }}</span>
          <FilterChip v-for="item in STATES" :key="item.id" :label="item.label" :pressed="state === item.id" :data-filter="`state-${item.id}`" @toggle="pickState(item.id)" />
        </div>
        <div class="flex flex-wrap items-center gap-2" role="group" :aria-label="COL_LAST_RUN">
          <span class="text-[0.8125rem] text-fg-muted">{{ COL_LAST_RUN }}</span>
          <FilterChip v-for="item in LAST_RUNS" :key="item.id" :label="item.label" :pressed="lastRun === item.id" :data-filter="`last-${item.id}`" @toggle="pickLastRun(item.id)" />
        </div>
        <button v-if="clearable" type="button" data-test="filters-clear" :class="`${LINK} cursor-pointer border-0 bg-transparent p-0 pointer-coarse:min-h-11`" @click="clear">{{ FILTER_CLEAR }}</button>
      </div>
    </div>

    <p v-if="groups.length === 0" data-test="automations-empty" role="status" class="m-0 max-w-[60ch] border-t border-line py-8 text-[0.9375rem] text-fg-muted">{{ emptyText }}</p>

    <template v-else>
      <div data-test="automation-columns" :class="`hidden gap-4 @3xl:grid px-2 text-[0.8125rem] text-fg-muted ${COLUMNS}`">
        <span>{{ COL_NAME }}</span><span>{{ COL_PROJECT }}</span><span>{{ COL_NEXT_RUN }}</span><span>{{ COL_LAST_RUN }}</span><span class="w-[34px]" />
      </div>
      <section v-for="group in groups" :key="group.id" data-test="automation-group" :data-group="group.id" class="flex flex-col">
        <GroupHeader :title="group.title" :count="group.items.length" />
        <ul class="m-0 flex list-none flex-col p-0">
          <!-- The whole row opens the automation; its name is the button of the keyboard, and the switch does not open. -->
          <li
            v-for="automation in group.items"
            :key="automation.id"
            data-test="automation-row"
            :data-id="automation.id"
            :data-selected="automation.id === selected ? 'true' : undefined"
            :class="[`relative grid cursor-pointer grid-cols-[minmax(0,1fr)_auto] items-center gap-x-4 gap-y-1 border-b border-line px-2 py-3 text-sm text-fg ${COLUMNS}`, automation.id === selected ? 'bg-card' : 'hover:bg-panel']"
            @click="emit('open', automation.id)"
          >
            <span class="flex min-w-0 flex-col gap-0.5">
              <button type="button" data-test="automation-name" :aria-current="automation.id === selected ? 'true' : undefined" class="min-w-0 cursor-pointer truncate border-0 bg-transparent p-0 text-left text-[0.9375rem] font-medium focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary" :class="automation.enabled ? 'text-fg' : 'text-fg-muted'">{{ automation.name }}</button>
              <span data-test="automation-schedule" class="truncate text-[0.8125rem] text-fg-muted">{{ scheduleLine(automation, now) }}</span>
              <GitHubWontFire :automation="automation" />
            </span>
            <AutomationOwner data-test="automation-target" :automation="automation" class="text-fg-muted @max-3xl:col-start-1 @max-3xl:text-[0.8125rem]" />
            <span class="flex min-w-0 items-baseline gap-1.5 text-fg @max-3xl:col-start-1 @max-3xl:text-[0.8125rem]">
              <span v-if="automation.enabled && automation.nextRunAt !== null" class="text-fg-muted @3xl:hidden">Próxima</span>
              <span data-test="automation-next" class="truncate tabular-nums" :class="automation.enabled ? '' : 'text-fg-muted'">{{ nextRunText(automation, now) }}</span>
            </span>
            <span class="flex min-w-0 items-center gap-1.5 @max-3xl:col-start-1 @max-3xl:text-[0.8125rem]" :class="failed(automation) ? 'text-diff-del-fg' : 'text-fg-muted'">
              <RunResultIcon v-if="automation.lastRun" :status="automation.lastRun.status" />
              <span data-test="automation-last" class="truncate">{{ lastRunText(automation, now) }}</span>
            </span>
            <!-- The switch keeps the place at the right of the name when the rest goes below it. -->
            <span class="flex items-center justify-end @max-3xl:col-start-2 @max-3xl:row-start-1 pointer-coarse:min-h-11 pointer-coarse:min-w-11" @click.stop>
              <ToggleSwitch data-test="automation-row-switch" :model-value="automation.enabled" :label="fill(automation.enabled ? PAUSE_NAMED : RESUME_NAMED, { name: automation.name })" :disabled="busy.has(automation.id)" @update:model-value="toggle(automation)" />
            </span>
          </li>
        </ul>
      </section>
    </template>
  </div>
</template>
