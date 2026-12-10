<script setup lang="ts">
import { computed, ref } from 'vue'
import { type ActivityRow, buildActivity } from '../../../bots/itemActivity'
import type { PendingComment } from '../../../bots/itemComments'
import { fill } from '../../../bots/texts'
import {
  ITEM_ACTIVITY_COMMENT_LABEL, ITEM_ACTIVITY_DISCARD, ITEM_ACTIVITY_NOT_SENT, ITEM_ACTIVITY_NO_COMMENTS, ITEM_ACTIVITY_RETRY,
  ITEM_ACTIVITY_SHOW_EARLIER, ITEM_ACTIVITY_TITLE, ITEM_ACTIVITY_YOU, ITEM_ASK_SENDING, ITEM_VIEW_SHOW_LESS, ITEM_VIEW_SHOW_MORE,
} from '../../../bots/textsItems'
import {
  ITEM_ACTIVITY_AFTER, ITEM_ACTIVITY_BEFORE, ITEM_ACTIVITY_EMPTY_VALUE, ITEM_ACTIVITY_IMAGES_ONE, ITEM_ACTIVITY_IMAGES_OTHER,
} from '../../../bots/textsItemsView'
import { renderMarkdown } from '../../../conversation/markdown'
import { useBotsStore } from '../../../stores/bots'
import type { BotItem, BotItemEvent } from '../../../types/api'
import BotItemCommentImage from './BotItemCommentImage.vue'

// The Activity of an item: what happened, one line per event ("Ana moveu este item para Em andamento"), the comments with their
// images, the lines of the workers, and the comments of the person that did not reach the backend (with "Tentar de novo" and
// "Descartar"). The page hands in the newest events; "Mostrar anteriores" (`hasEarlier`) asks it for older ones.
const props = defineProps<{
  item: BotItem
  events: readonly BotItemEvent[]
  pending: readonly PendingComment[]
  /** There are older events the page is not showing. */
  hasEarlier: boolean
}>()
const emit = defineEmits<{ more: []; retry: [requestId: string]; discard: [requestId: string] }>()

const bots = useBotsStore()
const nameOf = (botId: string) => bots.byId(botId)?.name ?? null

const rows = computed<ActivityRow[]>(() => buildActivity(props.item, props.events, nameOf, Date.now()))
const hasComments = computed(() => props.events.some((event) => event.kind === 'commented') || props.pending.length > 0)

const timeFormat = new Intl.DateTimeFormat('pt-BR', { hour: '2-digit', minute: '2-digit' })
const dayFormat = new Intl.DateTimeFormat('pt-BR', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })
const yearFormat = new Intl.DateTimeFormat('pt-BR', { day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' })

/** "14:32" today, "17 de dez., 14:32" this year, with the year before that. */
function timeOf(at: number): string {
  const now = new Date()
  const date = new Date(at)
  if (date.toDateString() === now.toDateString()) return timeFormat.format(date)
  return (date.getFullYear() === now.getFullYear() ? dayFormat : yearFormat).format(date)
}

const fullTime = (at: number) => new Date(at).toLocaleString('pt-BR')

// The change of a field (before and after) is folded under its line.
const openChanges = ref<Record<string, boolean>>({})
const toggleChange = (key: string) => { openChanges.value[key] = !openChanges.value[key] }
const valueText = (value: string | null) => value ?? ITEM_ACTIVITY_EMPTY_VALUE

const imageCount = (count: number) => fill(count === 1 ? ITEM_ACTIVITY_IMAGES_ONE : ITEM_ACTIVITY_IMAGES_OTHER, { count })
</script>

<template>
  <section data-test="item-activity" aria-labelledby="item-activity-title" class="flex flex-col gap-2">
    <h3 id="item-activity-title" class="m-0 text-xs font-semibold tracking-wide text-fg-muted uppercase">{{ ITEM_ACTIVITY_TITLE }}</h3>
    <ol class="m-0 flex list-none flex-col gap-2 p-0">
      <li v-for="row in rows" :key="`${item.uid}:${row.key}`">
        <div v-if="row.type === 'line'" data-test="activity-line" class="text-[0.84375rem] leading-[1.6] text-fg-muted [overflow-wrap:anywhere]">
          <span>{{ row.text }}{{ row.note ? `: ${row.note}` : '' }}</span>
          <button
            v-if="row.change"
            type="button"
            data-test="activity-diff-toggle"
            :aria-expanded="!!openChanges[row.key]"
            class="ml-2 cursor-pointer rounded border-0 bg-transparent p-0 text-xs text-info-soft hover:underline focus-visible:outline-2 focus-visible:outline-primary"
            @click="toggleChange(row.key)"
          >{{ openChanges[row.key] ? ITEM_VIEW_SHOW_LESS : ITEM_VIEW_SHOW_MORE }}</button>
          <dl v-if="row.change && openChanges[row.key]" data-test="activity-diff" class="m-0 mt-1 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 rounded-md border border-line bg-card p-2 text-xs">
            <dt class="text-fg-subtle">{{ ITEM_ACTIVITY_BEFORE }}</dt>
            <dd class="m-0 whitespace-pre-wrap text-fg">{{ valueText(row.change.before) }}</dd>
            <dt class="text-fg-subtle">{{ ITEM_ACTIVITY_AFTER }}</dt>
            <dd class="m-0 whitespace-pre-wrap text-fg">{{ valueText(row.change.after) }}</dd>
          </dl>
        </div>
        <div v-else-if="row.type === 'worker'" data-test="activity-worker" class="text-[0.84375rem] leading-[1.6] text-fg-muted [overflow-wrap:anywhere]">
          <span>{{ row.text }}</span><span v-if="row.extra" class="block text-fg-subtle">{{ ' ' }}{{ row.extra }}</span>
        </div>
        <article
          v-else
          data-test="activity-comment"
          :aria-label="fill(ITEM_ACTIVITY_COMMENT_LABEL, { name: row.who, time: timeOf(row.at) })"
          class="rounded-lg border border-line-strong bg-card px-3 py-2"
        >
          <header class="flex items-baseline gap-2 text-xs" aria-hidden="true">
            <span data-test="comment-who" class="font-semibold text-fg">{{ row.who }}</span>
            <time :datetime="new Date(row.at).toISOString()" :title="fullTime(row.at)" class="text-fg-subtle">{{ timeOf(row.at) }}</time>
          </header>
          <!-- eslint-disable-next-line vue/no-v-html -- `renderMarkdown` never lets raw HTML through (`html: false`). -->
          <div v-if="row.text" class="markdown mt-1 text-sm" v-html="renderMarkdown(row.text)" />
          <div v-if="row.images" class="mt-2 flex flex-wrap gap-2">
            <BotItemCommentImage v-for="index in row.images" :key="`${item.uid}:${row.eventId}:${index}`" :uid="item.uid" :event-id="row.eventId" :index="index - 1" />
          </div>
        </article>
      </li>
      <li v-for="entry in pending" :key="entry.requestId" data-test="activity-pending" class="rounded-lg border border-dashed border-line-strong px-3 py-2">
        <header class="flex items-baseline gap-2 text-xs">
          <span class="font-semibold text-fg">{{ ITEM_ACTIVITY_YOU }}</span>
          <time :datetime="new Date(entry.at).toISOString()" class="text-fg-subtle">{{ timeOf(entry.at) }}</time>
        </header>
        <p v-if="entry.text" class="m-0 mt-1 text-sm whitespace-pre-wrap text-fg [overflow-wrap:anywhere]">{{ entry.text }}</p>
        <p v-if="entry.images.length" class="m-0 mt-1 text-xs text-fg-muted">{{ imageCount(entry.images.length) }}</p>
        <p v-if="entry.sending" role="status" class="m-0 mt-1 text-xs text-fg-muted">{{ ITEM_ASK_SENDING }}</p>
        <p v-else class="m-0 mt-1 flex flex-wrap items-center gap-3 text-xs">
          <span class="text-diff-del-fg">{{ ITEM_ACTIVITY_NOT_SENT }}</span>
          <button
            type="button"
            data-test="pending-retry"
            class="cursor-pointer rounded border-0 bg-transparent p-0 text-xs text-info-soft hover:underline focus-visible:outline-2 focus-visible:outline-primary"
            @click="emit('retry', entry.requestId)"
          >{{ ITEM_ACTIVITY_RETRY }}</button>
          <button
            type="button"
            data-test="pending-discard"
            class="cursor-pointer rounded border-0 bg-transparent p-0 text-xs text-fg-muted hover:text-fg hover:underline focus-visible:outline-2 focus-visible:outline-primary"
            @click="emit('discard', entry.requestId)"
          >{{ ITEM_ACTIVITY_DISCARD }}</button>
        </p>
      </li>
    </ol>
    <button
      v-if="hasEarlier"
      type="button"
      data-test="activity-more"
      class="h-8 w-fit cursor-pointer rounded-lg border border-line-strong bg-transparent px-3 text-sm font-medium text-fg hover:bg-card focus-visible:outline-2 focus-visible:outline-primary"
      @click="emit('more')"
    >{{ ITEM_ACTIVITY_SHOW_EARLIER }}</button>
    <p v-if="!hasComments" data-test="activity-no-comments" class="m-0 text-[0.84375rem] text-fg-subtle">{{ ITEM_ACTIVITY_NO_COMMENTS }}</p>
  </section>
</template>
