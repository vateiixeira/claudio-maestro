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
  /** The entry whose "Copiar" is repeated by the end line of the turn: on touch, only that one stays. */
  copiedBelow?: number
  /** The time already written above the entries: the first one does not say it again. */
  startedAt?: string
}>()
const emit = defineEmits<{ toggle: [entry: { id: string; items: ToolItem[] }]; reveal: []; unfold: [] }>()

/** An answer with nothing else in sight is just the words under the name: no thread, no dot. */
const isPlain = (rows: { entry: TurnEntry; index: number }[]) =>
  rows.length === 1 && rows[0]!.entry.kind === 'item' && rows[0]!.entry.item.type === 'text' && !props.marks?.[rows[0]!.index]?.length
/** The entries in at most two stretches: the folded one and the rest. */
const stretches = computed(() => {
  const all = props.entries.map((entry, index) => ({ entry, index }))
  const cut = Math.min(props.foldUntil ?? 0, all.length)
  return [{ folded: true, rows: all.slice(0, cut) }, { folded: false, rows: all.slice(cut) }]
    .filter((s) => s.rows.length > 0 || !s.folded)
    .map((s) => ({ ...s, plain: !s.folded && isPlain(s.rows) }))
})
/** The day to say above an entry. A day that starts in the folded steps is also said above the first entry in sight. */
const dayAt = (index: number): number | undefined => {
  if (index !== props.foldUntil) return props.days?.[index]
  for (let i = index; i >= 0; i--) if (props.days?.[i] !== undefined) return props.days[i]
  return undefined
}
// The time at the end of the row, once per minute: a row says it only when what comes before it does not.
const timeOf = (index: number): string => {
  const at = startOf(props.entries[index]!)
  if (at == null) return ''
  const text = clockTime(at)
  if (dayAt(index) !== undefined) return text
  const before = index > 0 ? startOf(props.entries[index - 1]!) : null
  return (index === 0 ? props.startedAt : before != null && clockTime(before)) === text ? '' : text
}
const times = computed(() => props.entries.map((_, index) => timeOf(index)))
/** The column of the times is there only when the turn has one to say. */
const timed = computed(() => times.value.some(Boolean))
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
      <RailNode kind="info" align="notice" />
      <OrchestrationTimelineRow class="min-w-0 grow" :entry="mark" />
    </div>
    <div
      v-for="stretch in stretches"
      :key="stretch.folded ? 'folded' : 'open'"
      :data-test="stretch.folded ? 'turn-folded' : undefined"
      class="relative flex min-w-0 flex-col gap-3"
      :class="{ '-mb-3': stretch.folded }"
      :hidden="(stretch.folded ? 'until-found' : undefined) as unknown as boolean"
      @beforematch="emit('unfold')"
    >
      <div v-if="!stretch.plain" data-test="rail-line" aria-hidden="true" class="absolute -top-2 bottom-2 left-[13px] w-px bg-line" />
      <template v-for="{ entry, index } in stretch.rows" :key="entryKey(entry)">
        <DayMark v-if="dayAt(index) !== undefined" :at="dayAt(index)!" class="relative bg-surface py-1" />
        <div data-test="turn-entry" :data-entry-id="entry.kind === 'group' ? entry.id : entry.item.id" class="relative flex items-start gap-3" :class="{ 'animate-enter': isLive(entryKey(entry)) }">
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
            <span v-if="stretch.plain" class="w-7 shrink-0" aria-hidden="true" />
            <RailNode v-else :kind="nodeKind(entry.item, sessionActive, waitingIds)" :align="railAlign(entry.item)" :live="isLive(entryKey(entry))" />
            <div class="flex min-w-0 grow flex-col" :class="{ 'copied-below': index === copiedBelow }">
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
          <span v-if="timed" data-test="entry-time" class="w-9 shrink-0 text-right text-xs leading-5 text-fg-subtle tabular-nums max-sm:hidden" :class="entry.kind === 'group' ? 'pt-2' : 'pt-[3px]'">{{ times[index] }}</span>
        </div>
        <div v-for="mark in marks?.[index] ?? []" :key="markKey(mark)" data-test="turn-mark" class="relative flex items-start gap-3">
          <RailNode kind="info" align="notice" />
          <OrchestrationTimelineRow class="min-w-0 grow" :entry="mark" />
        </div>
      </template>
    </div>
  </div>
</template>

<style scoped>
@media (hover: none) { .copied-below :deep([data-test='copy-line']) { display: none; } }
</style>
