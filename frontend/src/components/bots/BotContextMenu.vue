<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import {
  MENU_COPY_PATH, MENU_DELETE, MENU_MARK_READ, MENU_MARK_UNREAD, MENU_MUTE, MENU_PAUSE, MENU_RENAME, MENU_RESUME,
  MENU_SETTINGS, MENU_UNMUTE,
} from '../../bots/textsSidebar'
import type { Bot } from '../../types/api'

export type BotMenuAction = 'rename' | 'settings' | 'pause' | 'resume' | 'copy-path' | 'mark-read' | 'mark-unread' | 'mute' | 'unmute' | 'delete'

// The menu of a bot in the sidebar, opened by the right button or by the "⋯" of the row. It only says what was chosen:
// the sidebar does the work. Teleported to the body, so no ancestor clips it; Esc, a click outside and Tab close it.
const props = defineProps<{ bot: Pick<Bot, 'paused' | 'notifications'>; unread: boolean; x: number; y: number }>()
const emit = defineEmits<{ select: [action: BotMenuAction]; close: [] }>()

const items = computed<{ id: BotMenuAction; label: string; danger?: boolean }[]>(() => [
  { id: 'rename', label: MENU_RENAME },
  { id: 'settings', label: MENU_SETTINGS },
  props.bot.paused ? { id: 'resume', label: MENU_RESUME } : { id: 'pause', label: MENU_PAUSE },
  { id: 'copy-path', label: MENU_COPY_PATH },
  props.unread ? { id: 'mark-read', label: MENU_MARK_READ } : { id: 'mark-unread', label: MENU_MARK_UNREAD },
  props.bot.notifications.muted ? { id: 'unmute', label: MENU_UNMUTE } : { id: 'mute', label: MENU_MUTE },
  { id: 'delete', label: MENU_DELETE, danger: true },
])

const WIDTH = 224
const root = ref<HTMLElement | null>(null)
const height = ref(0)
let opener: HTMLElement | null = null
// On a phone the menu is a sheet at the bottom edge, near the thumb (`menu-panel`), wherever it was asked for.
const phone = window.innerWidth < 640
const style = computed(() => (phone ? { left: '0', right: '0', bottom: '0' } : {
  left: `${Math.max(8, Math.min(props.x, window.innerWidth - WIDTH - 8))}px`,
  top: `${Math.max(8, Math.min(props.y, window.innerHeight - height.value - 8))}px`,
  width: `${WIDTH}px`,
}))

function entries(): HTMLElement[] {
  return [...(root.value?.querySelectorAll<HTMLElement>('[role="menuitem"]') ?? [])]
}

function onKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape') {
    event.preventDefault()
    emit('close')
    return
  }
  if (event.key === 'Tab') {
    // The panel lives in the body: leave it and let the focus go back to the opener.
    emit('close')
    return
  }
  const list = entries()
  if (!list.length || !root.value?.contains(document.activeElement)) return
  const current = list.indexOf(document.activeElement as HTMLElement)
  let next: number | null = null
  if (event.key === 'ArrowDown') next = (current + 1) % list.length
  else if (event.key === 'ArrowUp') next = (current - 1 + list.length) % list.length
  else if (event.key === 'Home') next = 0
  else if (event.key === 'End') next = list.length - 1
  if (next === null) return
  event.preventDefault()
  list[next]?.focus()
}

function onPointerdown(event: Event): void {
  if (event.target instanceof Node && root.value?.contains(event.target)) return
  emit('close')
}

onMounted(() => {
  opener = document.activeElement instanceof HTMLElement ? document.activeElement : null
  height.value = root.value?.offsetHeight ?? 0
  document.addEventListener('keydown', onKeydown)
  document.addEventListener('pointerdown', onPointerdown)
  entries()[0]?.focus()
})

onBeforeUnmount(() => {
  document.removeEventListener('keydown', onKeydown)
  document.removeEventListener('pointerdown', onPointerdown)
  // Give the focus back, unless it already went somewhere else on its own.
  const active = document.activeElement
  if (opener?.isConnected && (active === document.body || (active && root.value?.contains(active)))) opener.focus()
})
</script>

<template>
  <Teleport to="body">
    <div class="menu-scrim" aria-hidden="true" />
    <div
      ref="root"
      role="menu"
      data-test="bot-menu"
      class="menu-panel fixed z-[60] flex flex-col rounded-lg border border-line-strong bg-card p-1 shadow-lg"
      :style="style"
    >
      <button
        v-for="item in items"
        :key="item.id"
        type="button"
        role="menuitem"
        data-test="bot-menu-item"
        :data-id="item.id"
        tabindex="-1"
        class="cursor-pointer rounded-md px-2.5 py-2 text-left text-sm focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-fg-muted"
        :class="item.danger ? 'text-diff-del-fg hover:bg-diff-del-bg focus:bg-diff-del-bg' : 'text-fg hover:bg-elevated focus:bg-elevated'"
        @click="emit('select', item.id)"
      >{{ item.label }}</button>
    </div>
  </Teleport>
</template>
