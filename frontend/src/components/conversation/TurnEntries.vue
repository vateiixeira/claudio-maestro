<script setup lang="ts">
import { computed } from 'vue'
import DayMark from './DayMark.vue'
import FoldText from './FoldText.vue'
import RailNode from './RailNode.vue'
import ConversationBlock from './ConversationBlock.vue'
import WorkBlock from './WorkBlock.vue'
import { railAlign } from '../../conversation/railAlign'
import { clockTime } from '../../conversation/days'
import { entryKey } from '../../conversation/liveItems'
import { nodeKind, type TurnEntry } from '../../conversation/turns'
import { groupNodeKind } from '../../conversation/work'
import type { DockTimelineEntry } from '../../types/api'
import type { ConversationItem, ToolItem } from '../../types/conversation'
import type { TaskEntry } from '../../conversation/tasks'
import type { TurnMarks } from '../../orchestration/timeline'
import OrchestrationTimelineRow from '../orchestration/OrchestrationTimelineRow.vue'

/** The rail of one turn: its text, thinking and tool rows, with the work blocks folded. */
const props = defineProps<{
  entries: TurnEntry[]
  sessionActive: boolean
  waitingIds: ReadonlySet<string>
  childrenOf: (toolUseId: string) => ConversationItem[]
  originOf?: (item: ToolItem) => string | undefined
  taskList: { tasks: TaskEntry[]; lastItemId: string | null } | null
  /** Whether a row arrived live (it enters with a motion). */
  isLive: (key: string) => boolean
  /** Open or closed state of a work block; the owner decides it. */
  isOpen: (entry: { id: string; items: ToolItem[] }) => boolean
  /** Lines of the orchestration timeline, by the entry they go after (`-1`: before the first one). */
  marks?: TurnMarks
  /** The entries before this one are folded away (0: none). They stay in the page, so the search of the browser finds them. */
  foldUntil?: number
  /** Long answers are cut, with a way to read the rest: the turn is no longer the last. */
  foldText?: boolean
  /** Days that start inside the turn (Unix seconds), by the entry they go before. */
  days?: Record<number, number>
}>()
const emit = defineEmits<{ toggle: [entry: { id: string; items: ToolItem[] }]; reveal: []; unfold: [] }>()

/** The entries in at most two stretches: the folded one and the rest. */
const stretches = computed(() => {
  const all = props.entries.map((entry, index) => ({ entry, index }))
  const cut = Math.min(props.foldUntil ?? 0, all.length)
  return [{ folded: true, rows: all.slice(0, cut) }, { folded: false, rows: all.slice(cut) }].filter((s) => s.rows.length > 0 || !s.folded)
})
/** The day to say above an entry. A day that starts in the folded steps is also said above the first entry in sight. */
const dayAt = (index: number): number | undefined => {
  if (index !== props.foldUntil) return props.days?.[index]
  for (let i = index; i >= 0; i--) if (props.days?.[i] !== undefined) return props.days[i]
  return undefined
}
// The time in the margin, once per minute: a row says it only when the one before it does not.
const timeOf = (index: number): string => {
  const at = startOf(props.entries[index]!)
  if (at == null) return ''
  const text = clockTime(at)
  const before = index > 0 ? startOf(props.entries[index - 1]!) : null
  return before != null && clockTime(before) === text && dayAt(index) === undefined ? '' : text
}

const markKey = (mark: DockTimelineEntry) => (mark.kind === 'start' ? `start:${mark.dispatchId}:${mark.at}` : `approval:${mark.approvalId}`)

/** The time the entry started, when the history says. */
function startOf(entry: TurnEntry): number | null {
  return (entry.kind === 'group' ? entry.items[0]?.at : entry.item.at) ?? null
}
/** When a work block ended: the start of the entry after it, or null for the last of the turn. */
const endOf = (index: number): number | null => {
  const next = props.entries[index + 1]
  return next ? startOf(next) : null
}
</script>

<template>
  <div class="relative flex flex-col gap-3">
    <div v-for="mark in marks?.[-1] ?? []" :key="markKey(mark)" data-test="turn-mark" class="relative flex items-start gap-3">
      <span class="w-9 shrink-0 max-sm:hidden" aria-hidden="true" />
      <RailNode kind="info" align="notice" />
      <OrchestrationTimelineRow class="min-w-0 grow" :entry="mark" />
    </div>
    <div
      v-for="stretch in stretches"
      :key="stretch.folded ? 'folded' : 'open'"
      :data-test="stretch.folded ? 'turn-folded' : undefined"
      class="relative flex min-w-0 flex-col gap-3"
      :hidden="(stretch.folded ? 'until-found' : undefined) as unknown as boolean"
      @beforematch="emit('unfold')"
    >
      <div aria-hidden="true" class="absolute top-2 bottom-2 left-[13px] w-px bg-line sm:left-[61px]" />
      <template v-for="{ entry, index } in stretch.rows" :key="entryKey(entry)">
        <DayMark v-if="dayAt(index) !== undefined" :at="dayAt(index)!" class="relative bg-surface py-1" />
        <div data-test="turn-entry" :data-entry-id="entry.kind === 'group' ? entry.id : entry.item.id" class="relative flex items-start gap-3" :class="{ 'animate-enter': isLive(entryKey(entry)) }">
          <span data-test="entry-time" class="w-9 shrink-0 pt-[5px] text-right text-xs leading-5 text-fg-subtle tabular-nums max-sm:hidden">{{ timeOf(index) }}</span>
          <template v-if="entry.kind === 'group'">
            <RailNode :kind="groupNodeKind(entry.items, sessionActive, waitingIds)" align="group" :live="isLive(entryKey(entry))" />
            <WorkBlock
              class="min-w-0 grow"
              :items="entry.items"
              :open="isOpen(entry)"
              :session-active="sessionActive"
              :waiting-ids="waitingIds"
              :children-of="childrenOf"
              :origin-of="originOf"
              :task-list="taskList"
              :end-at="endOf(index)"
              @toggle="$emit('toggle', entry)"
            />
          </template>
          <template v-else>
            <RailNode :kind="nodeKind(entry.item, sessionActive, waitingIds)" :align="railAlign(entry.item)" :live="isLive(entryKey(entry))" />
            <div class="flex min-w-0 grow flex-col">
              <component :is="entry.item.type === 'text' ? FoldText : 'div'" v-bind="entry.item.type === 'text' ? { folded: !!foldText, more: 'Ler a resposta inteira' } : {}">
                <ConversationBlock
                  :item="entry.item"
                  :session-active="sessionActive"
                  :children-of="childrenOf"
                  :task-list="taskList"
                  @reveal="$emit('reveal')"
                />
              </component>
            </div>
          </template>
        </div>
        <div v-for="mark in marks?.[index] ?? []" :key="markKey(mark)" data-test="turn-mark" class="relative flex items-start gap-3">
          <span class="w-9 shrink-0 max-sm:hidden" aria-hidden="true" />
          <RailNode kind="info" align="notice" />
          <OrchestrationTimelineRow class="min-w-0 grow" :entry="mark" />
        </div>
      </template>
    </div>
  </div>
</template>
