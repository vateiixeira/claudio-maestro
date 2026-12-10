<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { DETAILS_DEFAULT_WIDTH, DETAILS_KEY_STEP, DETAILS_MIN_WIDTH, clampDetailsWidth, detailsMaxWidth } from '../../detailsWidthPref'
import { readPanelWidth, writePanelWidth, type BotPanelTab } from '../../bots/botPanelPref'
import { ROW_NEEDS_YOU_ONE, ROW_NEEDS_YOU_OTHER, fill } from '../../bots/texts'
import { PANEL_HIDE, PANEL_RESIZE, PANEL_RESIZE_HINT, PANEL_SETTINGS_TITLE, PANEL_TAB_CHATS, PANEL_TAB_HOME } from '../../bots/textsPage'
import { useBotsStore } from '../../stores/bots'
import type { Bot } from '../../types/api'
import IconClose from '../icons/IconClose.vue'
import BotItemView from './items/BotItemView.vue'
import BotChatsTab from './BotChatsTab.vue'
import BotStartTab from './BotStartTab.vue'

// The side panel of the bot: "Início" (the bot, what needs the person) and "Conversas" (its chats and workers). Same mold as
// the details panel of a conversation: fixed beside the page from 1200 px, a drawer below that; the width is dragged and kept
// under a key of its own. With `settings` the body is the `settings` slot (the page puts `BotSettings` there). With `?item=<uid>` on
// "Início" the body is the page of that item instead of the start tab; the tab itself stays the current one, with the count of
// what waits on the person (the approvals and questions, and the items in Needs you) on it.
const props = defineProps<{ bot: Bot; tab: BotPanelTab; drawer?: boolean; settings?: boolean }>()
const emit = defineEmits<{ close: []; 'update:tab': [tab: BotPanelTab] }>()

const route = useRoute()
const router = useRouter()
const bots = useBotsStore()

const itemUid = computed(() => (typeof route.query.item === 'string' && route.query.item ? route.query.item : null))

// Back from the item: the same page without `item`, in place (the stepper replaces too, so "back" is one step whatever came before).
function closeItem() {
  const { item: _item, ...rest } = route.query
  void router.replace({ query: rest })
}

// What waits on the person: the pending approvals and questions of the bot's chats and workers, and its Needs you items.
const waiting = computed(() => {
  const overview = bots.overview[props.bot.id]
  return overview ? overview.pending.length + overview.needsYou : 0
})

const TABS: Array<{ id: BotPanelTab; label: string }> = [
  { id: 'home', label: PANEL_TAB_HOME },
  { id: 'chats', label: PANEL_TAB_CHATS },
]

function select(tab: BotPanelTab) {
  emit('update:tab', tab)
}

function onTabKey(event: KeyboardEvent, index: number) {
  const step = event.key === 'ArrowRight' ? 1 : event.key === 'ArrowLeft' ? -1 : 0
  if (!step) return
  event.preventDefault()
  const next = TABS[(index + step + TABS.length) % TABS.length]!
  select(next.id)
  const list = (event.currentTarget as HTMLElement | null)?.parentElement
  setTimeout(() => list?.querySelector<HTMLElement>(`[data-test="panel-tab-${next.id}"]`)?.focus())
}

// With the settings in the body no tab is the current one: picking one leaves the settings.
const current = computed(() => (props.settings ? null : props.tab))

const viewport = ref(window.innerWidth)
const onWindowResize = () => { viewport.value = window.innerWidth }
onMounted(() => window.addEventListener('resize', onWindowResize))
onBeforeUnmount(() => window.removeEventListener('resize', onWindowResize))

const width = ref(readPanelWidth())
const applied = computed(() => clampDetailsWidth(width.value, viewport.value, props.drawer))
const maxWidth = computed(() => detailsMaxWidth(viewport.value, props.drawer))

// The handle sits on the left edge: moving the pointer left makes the panel wider.
let drag: { startX: number; startWidth: number } | null = null
function startDrag(event: PointerEvent) {
  event.preventDefault()
  ;(event.currentTarget as HTMLElement | null)?.setPointerCapture?.(event.pointerId)
  drag = { startX: event.clientX, startWidth: applied.value }
}
function moveDrag(event: PointerEvent) {
  if (!drag) return
  width.value = clampDetailsWidth(drag.startWidth + (drag.startX - event.clientX), viewport.value, props.drawer)
}
function endDrag() {
  if (!drag) return
  drag = null
  writePanelWidth(applied.value)
}
function onResizeKey(event: KeyboardEvent) {
  const delta = event.key === 'ArrowLeft' ? DETAILS_KEY_STEP : event.key === 'ArrowRight' ? -DETAILS_KEY_STEP : 0
  if (!delta) return
  event.preventDefault()
  width.value = clampDetailsWidth(applied.value + delta, viewport.value, props.drawer)
  writePanelWidth(width.value)
}
function resetWidth() {
  width.value = DETAILS_DEFAULT_WIDTH
  writePanelWidth(width.value)
}
</script>

<template>
  <aside
    data-test="bot-panel"
    :aria-label="bot.name"
    class="relative flex h-full shrink-0 flex-col border-l border-line-strong bg-bg"
    :class="drawer ? 'max-w-full' : ''"
    :style="{ width: `${applied}px` }"
  >
    <div
      data-test="bot-panel-resize"
      role="separator"
      aria-orientation="vertical"
      :aria-label="PANEL_RESIZE"
      tabindex="0"
      :aria-valuenow="applied"
      :aria-valuemin="DETAILS_MIN_WIDTH"
      :aria-valuemax="maxWidth"
      :title="PANEL_RESIZE_HINT"
      class="absolute inset-y-0 -left-1 z-10 w-2 cursor-col-resize touch-none hover:bg-line-strong focus-visible:bg-fg-muted/40 focus-visible:outline-none"
      @pointerdown="startDrag"
      @pointermove="moveDrag"
      @pointerup="endDrag"
      @pointercancel="endDrag"
      @dblclick="resetWidth"
      @keydown="onResizeKey"
    />
    <header class="flex min-h-12 shrink-0 items-center gap-2 border-b border-line px-4">
      <div role="tablist" :aria-label="bot.name" class="flex grow items-center gap-1">
        <button
          v-for="(item, index) in TABS"
          :id="`bot-panel-tab-${item.id}`"
          :key="item.id"
          type="button"
          role="tab"
          :data-test="`panel-tab-${item.id}`"
          :aria-selected="current === item.id"
          aria-controls="bot-panel-tabpanel"
          :tabindex="(current ?? tab) === item.id ? 0 : -1"
          class="h-8 cursor-pointer rounded-md border-0 bg-transparent px-2.5 text-sm font-semibold focus-visible:outline-2 focus-visible:outline-primary"
          :class="current === item.id ? 'text-fg' : 'font-medium text-fg-muted hover:bg-card hover:text-fg'"
          @click="select(item.id)"
          @keydown="onTabKey($event, index)"
        >{{ item.label }}<template v-if="item.id === 'home' && waiting > 0">
          <span data-test="panel-tab-badge" aria-hidden="true" class="ml-1.5 inline-flex min-w-4 items-center justify-center rounded-full bg-secondary-tint px-1 text-[0.6875rem] leading-4 font-semibold text-secondary">{{ waiting }}</span>
          <span class="sr-only">, {{ fill(waiting === 1 ? ROW_NEEDS_YOU_ONE : ROW_NEEDS_YOU_OTHER, { count: waiting }) }}</span>
        </template></button>
      </div>
      <button
        v-if="drawer"
        type="button"
        data-test="bot-panel-close"
        :aria-label="PANEL_HIDE"
        :title="PANEL_HIDE"
        class="flex size-8 cursor-pointer items-center justify-center rounded-md border-0 bg-transparent p-0 text-fg-muted hover:bg-card hover:text-fg focus-visible:outline-2 focus-visible:outline-primary"
        @click="emit('close')"
      ><IconClose :size="14" /></button>
    </header>
    <div id="bot-panel-tabpanel" role="tabpanel" :aria-labelledby="settings ? 'bot-panel-settings-title' : `bot-panel-tab-${tab}`" class="min-h-0 grow" :class="itemUid && tab === 'home' && !settings ? 'flex flex-col overflow-hidden' : 'overflow-y-auto'">
      <template v-if="settings">
        <h2 id="bot-panel-settings-title" class="m-0 px-4 pt-4 text-base font-semibold text-fg">{{ PANEL_SETTINGS_TITLE }}</h2>
        <slot name="settings">
          <div data-test="bot-settings-slot" />
        </slot>
      </template>
      <BotItemView v-else-if="tab === 'home' && itemUid" :uid="itemUid" :bot-id="bot.id" stepper @back="closeItem" />
      <BotStartTab v-else-if="tab === 'home'" :bot="bot" />
      <BotChatsTab v-else :bot="bot" />
    </div>
  </aside>
</template>
