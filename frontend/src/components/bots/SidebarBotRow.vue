<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { RouterLink } from 'vue-router'
import BotAvatar, { type BotBadge } from './BotAvatar.vue'
import IconChevron from '../icons/IconChevron.vue'
import BotSuggestionsCount from './routines/BotSuggestionsCount.vue'
import { sidebarItemClass } from '../sidebar/itemClass'
import { contextPoint } from '../marks/menuPoint'
import { botRoute } from '../../bots/routes'
import { secondLine } from '../../bots/secondLine'
import { fill } from '../../bots/texts'
import { ROW_FOLD, ROW_MORE_ACTIONS, ROW_RENAME_FIELD, ROW_UNFOLD } from '../../bots/textsSidebar'
import { formatElapsedShort } from '../../format'
import { useMinuteClock } from '../../minuteClock'
import type { Bot, BotOverview } from '../../types/api'

// One bot of the sidebar: face with the badge of its state, name, time of the last activity and a second line. The chevron
// unfolds its chats (the parent draws them); "⋯" and the right button ask for the menu; while renaming, the name is a field.
const props = defineProps<{
  bot: Bot
  overview?: BotOverview | null
  active: boolean
  unfolded: boolean
  renaming: boolean
}>()
const emit = defineEmits<{
  toggle: []
  rename: []
  menu: [point: { x: number; y: number }]
  'rename-commit': [name: string]
  'rename-cancel': []
}>()

const now = useMinuteClock()
const second = computed(() => secondLine(props.bot, props.overview))
const time = computed(() => {
  const at = props.overview?.lastActivityAt
  return at ? formatElapsedShort(at, now.value) : null
})
const badge = computed<BotBadge | null>(() => {
  if ((props.overview?.needsYou ?? 0) > 0) return 'needs_you'
  if (props.overview?.replying) return 'replying'
  if (props.overview?.unread) return 'unread'
  return props.bot.paused ? 'paused' : null
})
const secondTone = computed(() => {
  if (second.value.kind === 'needs_you') return 'font-medium text-secondary'
  if (second.value.kind === 'replying') return 'text-primary-soft'
  return 'text-fg-subtle'
})

// The field of the rename: Enter keeps the name, Esc and a click away leave it as it was.
const draft = ref(props.bot.name)
const field = ref<HTMLInputElement | null>(null)
watch(
  () => props.renaming,
  async (on) => {
    if (!on) return
    draft.value = props.bot.name
    await nextTick()
    field.value?.focus()
    field.value?.select()
  },
  { immediate: true },
)

function openFromButton(event: MouseEvent) {
  const box = (event.currentTarget as HTMLElement).getBoundingClientRect()
  emit('menu', { x: box.left, y: box.bottom })
}
</script>

<template>
  <div
    data-test="bot-row"
    :data-bot-id="bot.id"
    class="group relative flex items-center"
    @contextmenu.prevent="emit('menu', contextPoint($event))"
  >
    <div v-if="renaming" :class="[sidebarItemClass(active), 'min-w-0 grow py-1']">
      <BotAvatar :bot="bot" :size="32" :badge="badge" decorative />
      <input
        ref="field"
        v-model="draft"
        data-test="bot-rename-input"
        type="text"
        maxlength="80"
        :aria-label="fill(ROW_RENAME_FIELD, { name: bot.name })"
        class="min-w-0 grow rounded-md border border-line-strong bg-surface px-1.5 py-0.5 text-[0.8125rem] font-medium text-fg focus-visible:outline-2 focus-visible:outline-primary"
        @keydown.enter.prevent="emit('rename-commit', draft)"
        @keydown.esc.prevent.stop="emit('rename-cancel')"
        @blur="emit('rename-cancel')"
      />
    </div>
    <RouterLink
      v-else
      :to="botRoute(bot.id)"
      :class="[sidebarItemClass(active), 'min-w-0 grow py-1 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-primary']"
      :aria-current="active ? 'page' : undefined"
      @dblclick.prevent="emit('rename')"
    >
      <BotAvatar :bot="bot" :size="32" :badge="badge" decorative />
      <span class="flex min-w-0 grow flex-col">
        <span class="flex min-w-0 items-baseline gap-2">
          <span data-test="bot-name" :title="bot.name" class="min-w-0 grow truncate text-[0.8125rem] font-medium text-fg">{{ bot.name }}</span>
          <span v-if="time" data-test="bot-time" class="shrink-0 font-mono text-[0.6875rem] text-fg-subtle tabular-nums">{{ time }}</span>
        </span>
        <span v-if="second.kind" data-test="bot-second-line" :title="second.text" class="truncate text-xs" :class="secondTone">{{ second.text }}</span>
      </span>
    </RouterLink>
    <BotSuggestionsCount :bot-id="bot.id" />
    <button
      type="button"
      data-test="bot-toggle"
      :aria-expanded="unfolded"
      :aria-label="fill(unfolded ? ROW_FOLD : ROW_UNFOLD, { name: bot.name })"
      class="flex size-6 shrink-0 cursor-pointer items-center justify-center rounded-md border-0 bg-transparent text-fg-subtle hover:bg-card hover:text-fg focus-visible:outline-2 focus-visible:outline-primary"
      @click="emit('toggle')"
    ><IconChevron :open="unfolded" :size="12" /></button>
    <button
      type="button"
      data-test="bot-menu-button"
      aria-haspopup="menu"
      :aria-label="fill(ROW_MORE_ACTIONS, { name: bot.name })"
      :title="fill(ROW_MORE_ACTIONS, { name: bot.name })"
      class="flex size-6 shrink-0 cursor-pointer items-center justify-center rounded-md border-0 bg-transparent text-fg-subtle opacity-0 group-hover:opacity-100 hover:bg-card hover:text-fg focus-visible:opacity-100 focus-visible:outline-2 focus-visible:outline-primary [@media(hover:none)]:opacity-100"
      @click="openFromButton"
    >
      <svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
        <circle cx="5" cy="12" r="1.8" /><circle cx="12" cy="12" r="1.8" /><circle cx="19" cy="12" r="1.8" />
      </svg>
    </button>
  </div>
</template>
