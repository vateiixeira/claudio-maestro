<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { RouterLink, useRouter } from 'vue-router'
import { openBotChatWithDraft } from '../../automations/drafts'
import { AUTOMATION_CARD_CAP, botUpcomingRows, isWait, rowState } from '../../automations/rows'
import { automationsRoute } from '../../automations/routes'
import { LOAD_FAILED } from '../../automations/texts'
import {
  GROUP_ALL, GROUP_EMPTY, GROUP_FOLD, GROUP_NEW, GROUP_NEW_DRAFT, GROUP_PAUSED_COUNT, GROUP_PAUSED_COUNT_ONE, GROUP_TITLE, GROUP_UNFOLD,
} from '../../automations/textsPanel'
import { useAutomationDelete } from '../../automations/useAutomationDelete'
import { useRoutineRowStates } from '../../bots/routineRowState'
import { fill } from '../../bots/texts'
import { useMinuteClock } from '../../minuteClock'
import { useAutomationsStore } from '../../stores/automations'
import { useBotRoutinesStore } from '../../stores/botRoutines'
import type { Bot } from '../../types/api'
import type { Automation } from '../../types/automations'
import AutomationDeleteDialog from './AutomationDeleteDialog.vue'
import BotAutomationRow from './BotAutomationRow.vue'
import BotLookAroundRow from './BotLookAroundRow.vue'
import BotTidyRow from './BotTidyRow.vue'
import BotWaitRow from './BotWaitRow.vue'

// The "Automações" group of the bot's panel (RA U 2): the two routines of the bot (the memory tidy-up and the Look around, always
// there, even off, and not counted below), its automations in a quiet order, its waits, and "Todas as N" when there are more than
// the panel shows. Folded, only the failed ones stay (the routines too). The group does not edit anything: it opens the chat with
// a draft ("+"), the automations page, or asks before deleting.
const props = defineProps<{ bot: Bot }>()

const router = useRouter()
const store = useAutomationsStore()
const clock = useMinuteClock()
const routines = useBotRoutinesStore()
const { ask, dialog, confirm, cancel } = useAutomationDelete()
const routineStates = useRoutineRowStates(() => props.bot)

/** The rows of the routines read the Suggestions and the tidy-up of the bot: read them here only if nothing has yet (the Start tab does too). */
function readRoutines(): void {
  const id = props.bot.id
  if (routines.upNext[id] === undefined && routines.tidy[id] === undefined) void routines.loadBot(id)
}

onMounted(() => {
  if (!store.loaded) void store.load()
  readRoutines()
})

// --- Fold: remembered per bot, open by default ---------------------------------------------------------

const foldKey = () => `maestro.bot-automations-fold.${props.bot.id}`
const readOpen = () => localStorage.getItem(foldKey()) !== '1'
const open = ref(readOpen())

function toggle(): void {
  open.value = !open.value
  if (open.value) localStorage.removeItem(foldKey())
  else localStorage.setItem(foldKey(), '1')
}

// --- Order: it changes when rows come or go or a run changes state, not when one is turned on or off ----------

const mine = computed(() => store.forBot(props.bot.id))

/** The `enabled` and `nextRunAt` the order was made with: turning one on or off (the backend then moves its next time) leaves it be. */
const frozen = new Map<string, { enabled: boolean; nextRunAt: number | null }>()

function signatureNow(): string {
  return mine.value.map((automation) => {
    const was = frozen.get(automation.id)
    const nextRunAt = was && was.enabled !== automation.enabled ? was.nextRunAt : automation.nextRunAt
    return [automation.id, automation.lastRun?.status ?? '', nextRunAt ?? '', automation.once?.by ?? ''].join('|')
  }).sort().join(';')
}

/** The signature of the layout on screen: `arrange` sets it after it moves `frozen`, so only a real change differs from it. */
let applied = ''

function arrange(): { shown: string[]; waits: string[] } {
  frozen.clear()
  for (const automation of mine.value) frozen.set(automation.id, { enabled: automation.enabled, nextRunAt: automation.nextRunAt })
  applied = signatureNow()
  const rows = botUpcomingRows(mine.value, clock.value)
  return { shown: rows.automations.map((automation) => automation.id), waits: rows.waits.map((automation) => automation.id) }
}

const layout = ref(arrange())

// The panel is reused when the person goes to another bot: it reads that bot's fold and makes its own order. It comes before the
// watcher of the signature, so that one finds the layout already made.
watch(() => props.bot.id, () => {
  open.value = readOpen()
  deleting.clear()
  layout.value = arrange()
  readRoutines()
})
watch(signatureNow, (signature) => {
  if (signature !== applied) layout.value = arrange()
})

/** The ids of the layout, as the automations the store has now (one deleted since is not drawn). */
function live(ids: string[]): Automation[] {
  return ids.map((id) => store.byId(id)).filter((automation): automation is Automation => automation !== undefined)
}

const shown = computed(() => live(layout.value.shown))
const waits = computed(() => live(layout.value.waits))

// --- What the rows and the link say --------------------------------------------------------------------

const own = computed(() => mine.value.filter((automation) => !isWait(automation)))
const pausedCount = computed(() => own.value.filter((automation) => rowState(automation) === 'paused').length)
const moreThanShown = computed(() => own.value.length > AUTOMATION_CARD_CAP)

const allText = computed(() => {
  const all = fill(GROUP_ALL, { count: own.value.length })
  if (pausedCount.value === 0) return all
  return `${all}, ${pausedCount.value === 1 ? GROUP_PAUSED_COUNT_ONE : fill(GROUP_PAUSED_COUNT, { count: pausedCount.value })}`
})

/** Folded, only the rows in trouble stay. */
const visible = computed(() => (open.value ? shown.value : shown.value.filter((automation) => rowState(automation) === 'failed')))
const visibleWaits = computed(() => (open.value ? waits.value : []))
const isEmpty = computed(() => mine.value.length === 0)
/** The routines are always in the group; folded, only one that failed stays. */
const showTidy = computed(() => open.value || routineStates.tidy.value === 'failed')
const showLook = computed(() => open.value || routineStates.look.value === 'failed')

// --- Actions -------------------------------------------------------------------------------------------

function newAutomation(): void {
  void openBotChatWithDraft(router, props.bot, GROUP_NEW_DRAFT)
}

const deleting = reactive(new Set<string>())

async function remove(automation: Automation): Promise<void> {
  if (deleting.has(automation.id) || !(await ask(automation))) return
  deleting.add(automation.id)
  try {
    await store.remove(automation.id)
  } finally {
    deleting.delete(automation.id)
  }
}
</script>

<template>
  <section data-test="bot-automations" :aria-label="GROUP_TITLE" class="flex flex-col gap-0.5">
    <div class="group flex min-h-10 items-center gap-1 border-b border-line-strong">
      <h3 class="m-0 min-w-0 grow">
        <button
          type="button"
          data-test="automations-toggle"
          :aria-expanded="open"
          :aria-label="open ? GROUP_FOLD : GROUP_UNFOLD"
          class="flex h-10 w-full min-w-0 cursor-pointer items-center gap-1.5 rounded-md border-0 bg-transparent px-1 text-left text-fg focus-visible:outline-2 focus-visible:outline-primary"
          @click="toggle"
        >
          <svg
            width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"
            class="shrink-0 transition-transform motion-reduce:transition-none" :class="open ? 'rotate-90' : ''"
          ><path d="m9 6 6 6-6 6" /></svg>
          <span data-test="automations-title" class="truncate text-[0.9375rem] font-semibold">{{ GROUP_TITLE }}</span>
        </button>
      </h3>
      <button
        type="button"
        data-test="automations-new"
        :aria-label="GROUP_NEW"
        :title="GROUP_NEW"
        class="inline-flex size-6 shrink-0 cursor-pointer items-center justify-center rounded-md border-0 bg-transparent p-0 text-fg-subtle opacity-0 pointer-coarse:size-11 pointer-coarse:opacity-100 group-hover:opacity-100 group-focus-within:opacity-100 hover:bg-card hover:text-fg focus-visible:opacity-100 focus-visible:outline-2 focus-visible:outline-primary"
        @click="newAutomation"
      >
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 5v14M5 12h14" /></svg>
      </button>
    </div>

    <ul v-if="showTidy || showLook" data-test="bot-routines" class="m-0 flex list-none flex-col gap-px p-0">
      <BotTidyRow v-if="showTidy" :bot="bot" />
      <BotLookAroundRow v-if="showLook" :bot="bot" :now="clock" />
    </ul>

    <p v-if="!store.loaded && store.failed" data-test="automations-failed" role="alert" class="m-0 px-2 py-1 text-xs text-diff-del-fg">{{ LOAD_FAILED }}</p>
    <template v-else-if="store.loaded">
      <ul v-if="visible.length > 0 || visibleWaits.length > 0" class="m-0 flex list-none flex-col gap-px p-0">
        <BotAutomationRow
          v-for="automation in visible"
          :key="automation.id"
          :automation="automation"
          :now="clock"
          :deleting="deleting.has(automation.id)"
          @delete="remove(automation)"
        />
        <BotWaitRow v-for="wait in visibleWaits" :key="wait.id" :automation="wait" :now="clock" />
      </ul>
      <RouterLink
        v-if="open && moreThanShown"
        :to="automationsRoute({ bot: bot.id })"
        data-test="automations-all"
        class="flex min-h-8 items-center justify-between gap-2 rounded-md px-1.5 text-[0.8125rem] pointer-coarse:min-h-11 text-fg-muted no-underline hover:bg-card hover:text-fg focus-visible:outline-2 focus-visible:outline-primary"
      >
        <span class="truncate">{{ allText }}</span>
        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" class="shrink-0"><path d="m9 6 6 6-6 6" /></svg>
      </RouterLink>
      <p v-if="open && isEmpty" data-test="automations-empty" class="m-0 px-1.5 py-1 text-sm text-fg-muted">{{ fill(GROUP_EMPTY, { name: bot.name }) }}</p>
    </template>

    <!-- To <body>: the panel may sit inside a size container, which would make it the frame of a fixed dialog. -->
    <Teleport to="body">
      <AutomationDeleteDialog v-if="dialog" v-bind="dialog" @confirm="confirm" @cancel="cancel" />
    </Teleport>
  </section>
</template>
