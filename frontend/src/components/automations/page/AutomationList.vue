<script setup lang="ts">
import GitHubWontFire from '../GitHubWontFire.vue'
import { computed, ref } from 'vue'
import { fill } from '../../../bots/texts'
import { filterAutomations, groupAutomations, queryTooLong, type LastRunFilter, type StateFilter } from '../../../automations/listing'
import { DELETED_BOT } from '../../../automations/texts'
import {
  COL_LAST_RUN, COL_NAME, COL_NEXT_RUN, COL_PROJECT, EMPTY_FILTERS, EMPTY_NONE, EMPTY_SEARCH, FILTER_BOT, FILTER_CLEAR, FILTER_ENABLED,
  FILTER_LAST_FAILED, FILTER_LAST_SUCCEEDED, FILTER_NEVER_RAN, FILTER_PAUSED, FILTER_STATE, GROUP_ACTIVE, GROUP_NEEDS_ATTENTION, GROUP_PAUSED,
  PAGE_SEARCH, PAGE_SEARCH_TOO_LONG,
} from '../../../automations/textsPage'
import { useBotsStore } from '../../../stores/bots'
import { useProjectsStore } from '../../../stores/projects'
import type { Automation } from '../../../types/automations'
import IconAlert from '../../icons/IconAlert.vue'
import IconClose from '../../icons/IconClose.vue'
import FilterChip from '../../ui/FilterChip.vue'
import GroupHeader from '../../ui/GroupHeader.vue'
import { lastRunText, nextRunText, scheduleLine, targetLabel } from './display'

// The list of the automations of the global page (RA U 6.1): search, filters, the three groups and the columns.
// `bot` is the bot the visit came for (`?bot=`): the pill that removes it is `clear-bot`.
const props = defineProps<{ automations: Automation[]; now: number; bot: string | null }>()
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

const query = ref('')
const state = ref<StateFilter | null>(null)
const lastRun = ref<LastRunFilter | null>(null)

const STATES: Array<{ id: StateFilter; label: string }> = [
  { id: 'enabled', label: FILTER_ENABLED },
  { id: 'paused', label: FILTER_PAUSED },
]
const LAST_RUNS: Array<{ id: LastRunFilter; label: string }> = [
  { id: 'failed', label: FILTER_LAST_FAILED },
  { id: 'succeeded', label: FILTER_LAST_SUCCEEDED },
  { id: 'never', label: FILTER_NEVER_RAN },
]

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

const COLUMNS = 'md:grid-cols-[minmax(0,2.2fr)_minmax(0,1.2fr)_minmax(0,1.1fr)_minmax(0,1.1fr)]'
</script>

<template>
  <div class="flex flex-col gap-3" data-test="automation-list">
    <div class="flex flex-col gap-2">
      <input
        v-model="query"
        type="search"
        data-test="automation-search"
        :placeholder="PAGE_SEARCH"
        :aria-label="PAGE_SEARCH"
        class="h-9 w-full max-w-md rounded-lg border border-line bg-transparent px-3 text-sm text-fg placeholder:text-fg-subtle focus-visible:outline-2 focus-visible:outline-primary"
      />
      <p v-if="tooLong" data-test="search-too-long" role="status" class="m-0 text-xs text-fg-muted">{{ PAGE_SEARCH_TOO_LONG }}</p>
      <div class="flex flex-wrap items-center gap-x-4 gap-y-2" data-test="automation-filters">
        <span v-if="bot !== null" class="inline-flex h-[30px] items-center gap-1.5 rounded-full border border-fg-muted bg-card pr-1.5 pl-[11px] text-[0.78125rem] text-fg" data-test="filter-bot">
          <span>{{ fill(FILTER_BOT, { name: botName }) }}</span>
          <button type="button" data-test="filter-bot-remove" :aria-label="`${FILTER_CLEAR}: ${fill(FILTER_BOT, { name: botName })}`" class="inline-flex size-5 cursor-pointer items-center justify-center rounded-full border-0 bg-transparent p-0 text-fg-subtle hover:bg-elevated hover:text-fg focus-visible:outline-2 focus-visible:outline-primary" @click="emit('clear-bot')">
            <IconClose :size="12" />
          </button>
        </span>
        <div class="flex flex-wrap items-center gap-1.5" role="group" :aria-label="FILTER_STATE">
          <span class="text-xs text-fg-subtle">{{ FILTER_STATE }}</span>
          <FilterChip v-for="item in STATES" :key="item.id" :label="item.label" :pressed="state === item.id" :data-filter="`state-${item.id}`" @toggle="pickState(item.id)" />
        </div>
        <div class="flex flex-wrap items-center gap-1.5" role="group" :aria-label="COL_LAST_RUN">
          <span class="text-xs text-fg-subtle">{{ COL_LAST_RUN }}</span>
          <FilterChip v-for="item in LAST_RUNS" :key="item.id" :label="item.label" :pressed="lastRun === item.id" :data-filter="`last-${item.id}`" @toggle="pickLastRun(item.id)" />
        </div>
        <button v-if="clearable" type="button" data-test="filters-clear" class="cursor-pointer border-0 bg-transparent p-0 text-xs text-fg-muted underline hover:text-fg focus-visible:outline-2 focus-visible:outline-primary" @click="clear">{{ FILTER_CLEAR }}</button>
      </div>
    </div>

    <p v-if="groups.length === 0" data-test="automations-empty" role="status" class="m-0 py-8 text-center text-sm text-fg-muted">{{ emptyText }}</p>

    <template v-else>
      <div data-test="automation-columns" :class="`hidden gap-3 px-2 font-mono text-[0.65625rem] tracking-[0.08em] text-fg-subtle uppercase md:grid ${COLUMNS}`">
        <span>{{ COL_NAME }}</span><span>{{ COL_PROJECT }}</span><span>{{ COL_NEXT_RUN }}</span><span>{{ COL_LAST_RUN }}</span>
      </div>
      <section v-for="group in groups" :key="group.id" data-test="automation-group" :data-group="group.id" class="flex flex-col">
        <GroupHeader :title="group.title" :count="group.items.length" />
        <button
          v-for="automation in group.items"
          :key="automation.id"
          type="button"
          data-test="automation-row"
          :data-id="automation.id"
          :class="`grid w-full cursor-pointer grid-cols-1 items-center gap-x-3 gap-y-1 border-0 border-b border-line bg-transparent px-2 py-2.5 text-left text-sm text-fg hover:bg-card focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-primary ${COLUMNS}`"
          @click="emit('open', automation.id)"
        >
          <span class="flex min-w-0 flex-col">
            <span data-test="automation-name" class="truncate font-medium" :class="automation.enabled ? '' : 'text-fg-muted'">{{ automation.name }}</span>
            <span data-test="automation-schedule" class="truncate text-xs text-fg-muted">{{ scheduleLine(automation, now) }}</span>
            <GitHubWontFire :automation="automation" />
          </span>
          <span data-test="automation-target" class="truncate text-fg-muted">{{ targetLabel(automation, names) }}</span>
          <span data-test="automation-next" class="truncate text-fg-muted">{{ nextRunText(automation, now) }}</span>
          <span data-test="automation-last" class="flex min-w-0 items-center gap-1.5 truncate" :class="automation.lastRun?.status === 'dispatch_failed' ? 'text-diff-del-fg' : 'text-fg-muted'">
            <IconAlert v-if="automation.lastRun?.status === 'dispatch_failed'" :size="13" />{{ lastRunText(automation, now) }}
          </span>
        </button>
      </section>
    </template>
  </div>
</template>
