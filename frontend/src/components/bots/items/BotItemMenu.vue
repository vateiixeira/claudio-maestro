<script setup lang="ts">
import { nextTick, onBeforeUnmount, ref, useSlots } from 'vue'

// The menu under the item buttons (status, snooze): a button the caller dresses (slot `trigger`, else just the `label`) and a
// panel with a title, entries with an optional hint on the right, and separators. Same keyboard and placement as `ui/MoreMenu.vue`
// (teleported to <body> so no ancestor clips it, flips up near the bottom, Esc closes only the menu), which has a fixed
// "more" button and cannot be reused here.

export interface BotItemMenuEntry {
  id: string
  label: string
  /** Muted text on the right (a time). */
  hint?: string
  /** A radio entry that is the current one. */
  checked?: boolean
  disabled?: boolean
  separatorBefore?: boolean
}

defineOptions({ inheritAttrs: false })

const props = withDefaults(defineProps<{
  /** The name of the button (when the slot gives none) and of the panel (when there is no `title`). */
  label: string
  /** A line above the entries; it also names the panel. */
  title?: string
  entries: BotItemMenuEntry[]
  /** `radio` makes the entries `menuitemradio`, with the current one checked. */
  kind?: 'item' | 'radio'
  disabled?: boolean
}>(), { kind: 'item', disabled: false })
const emit = defineEmits<{ select: [id: string]; open: [] }>()
const slots = useSlots()

const open = ref(false)
const root = ref<HTMLElement | null>(null)
const trigger = ref<HTMLButtonElement | null>(null)
const menu = ref<HTMLElement | null>(null)

// A disabled entry (the current status) still takes the focus, so a keyboard user can read it; it just does nothing.
const focusable = () => Array.from(menu.value?.querySelectorAll<HTMLElement>('[role^="menuitem"]') ?? [])

const GAP = 4
const MARGIN = 8

function place() {
  const button = trigger.value
  const panel = menu.value
  if (!button || !panel) return
  // On a phone the menu is a sheet at the bottom edge, as `ui/MoreMenu` is.
  if (window.innerWidth < 640) {
    Object.assign(panel.style, { left: '0', right: '0', top: '', bottom: '0', maxHeight: '80dvh', visibility: '' })
    return
  }
  const rect = button.getBoundingClientRect()
  const above = rect.top - GAP - MARGIN
  const below = window.innerHeight - rect.bottom - GAP - MARGIN
  const down = panel.scrollHeight + 2 <= below || below >= above
  const left = Math.max(MARGIN, Math.min(rect.left, window.innerWidth - panel.offsetWidth - MARGIN))
  const style = panel.style
  style.right = ''
  style.left = `${left}px`
  style.top = down ? `${rect.bottom + GAP}px` : ''
  style.bottom = down ? '' : `${window.innerHeight - rect.top + GAP}px`
  style.maxHeight = `${Math.max(0, down ? below : above)}px`
  style.visibility = ''
}

async function show() {
  if (props.disabled) return
  emit('open')
  open.value = true
  document.addEventListener('pointerdown', onOutside)
  window.addEventListener('resize', onResize)
  window.addEventListener('scroll', onScroll, true)
  await nextTick()
  place()
  // The focus starts on the checked entry (the current one) when there is one.
  const list = focusable()
  const first = list.find((entry) => entry.getAttribute('aria-checked') === 'true') ?? list[0]
  if (first) first.focus()
  else menu.value?.focus()
}

function removeListeners() {
  document.removeEventListener('pointerdown', onOutside)
  window.removeEventListener('resize', onResize)
  window.removeEventListener('scroll', onScroll, true)
}

function hide(returnFocus = true) {
  open.value = false
  removeListeners()
  if (returnFocus) trigger.value?.focus()
}

function onOutside(event: Event) {
  const target = event.target as Node
  if (!root.value?.contains(target) && !menu.value?.contains(target)) hide(false)
}
function hideKeepingFocus() {
  hide(!!menu.value?.contains(document.activeElement))
}
function onResize() {
  hideKeepingFocus()
}
function onScroll(event: Event) {
  const target = event.target as Node | null
  const button = trigger.value
  if (!button || (target && menu.value?.contains(target))) return
  const moved = !target || target === document || target === document.documentElement || target.contains(button)
  if (!moved) return
  const rect = button.getBoundingClientRect()
  const visible = rect.bottom > 0 && rect.top < window.innerHeight && rect.right > 0 && rect.left < window.innerWidth
  if (visible) place()
  else hideKeepingFocus()
}
onBeforeUnmount(removeListeners)

function toggle() {
  if (open.value) hide()
  else void show()
}

// Enter is handled here so the click the browser would fire does not toggle a second time. Space keeps the native click.
function onTriggerKey(event: KeyboardEvent) {
  if (event.key === 'Enter' || event.key === 'ArrowDown' || event.key === 'ArrowUp') {
    event.preventDefault()
    if (!open.value) void show()
  }
}

function onMenuKey(event: KeyboardEvent) {
  const list = focusable()
  const current = list.indexOf(document.activeElement as HTMLElement)
  let next: number | null = null
  if (list.length) {
    if (event.key === 'ArrowDown') next = (current + 1) % list.length
    else if (event.key === 'ArrowUp') next = (current - 1 + list.length) % list.length
    else if (event.key === 'Home') next = 0
    else if (event.key === 'End') next = list.length - 1
  }
  if (event.key === 'Escape') {
    // Only the menu closes: a dialog around it must not see this Esc.
    event.preventDefault()
    event.stopPropagation()
    hide()
    return
  }
  if (event.key === 'Tab') {
    hide()
    return
  }
  if (next !== null) {
    event.preventDefault()
    list[next]?.focus()
  }
}

function choose(entry: BotItemMenuEntry) {
  if (entry.disabled) return
  hide()
  emit('select', entry.id)
}

defineExpose({
  /** Opens the menu (for a keyboard shortcut of the screen). */
  open: () => { if (!open.value) void show() },
  close: () => { if (open.value) hide() },
})
</script>

<template>
  <span ref="root" class="contents">
    <button
      ref="trigger"
      type="button"
      data-test="item-menu-trigger"
      v-bind="$attrs"
      :aria-label="slots.trigger ? undefined : label"
      :title="slots.trigger ? undefined : label"
      aria-haspopup="menu"
      :aria-expanded="open"
      :disabled="disabled"
      class="inline-flex cursor-pointer items-center gap-1.5 rounded-md border-0 bg-transparent p-1 text-fg-subtle pointer-coarse:min-h-11 pointer-coarse:min-w-11 hover:bg-card hover:text-fg focus-visible:outline-2 focus-visible:outline-primary disabled:cursor-default disabled:opacity-50 disabled:hover:bg-transparent aria-expanded:bg-card aria-expanded:text-fg"
      @click="toggle"
      @keydown="onTriggerKey"
    >
      <slot name="trigger">
        <slot name="trigger-icon" />
      </slot>
    </button>
    <Teleport to="body">
      <div v-if="open" class="menu-scrim" aria-hidden="true" />
      <div
        v-if="open"
        ref="menu"
        role="menu"
        tabindex="-1"
        :aria-label="title ?? label"
        style="position: fixed; visibility: hidden"
        class="menu-panel z-[60] flex min-w-48 flex-col overflow-y-auto rounded-lg border border-line-strong bg-card p-1 shadow-lg outline-none"
        @keydown="onMenuKey"
      >
        <p v-if="title" data-test="item-menu-title" class="m-0 px-2.5 py-1.5 text-xs font-medium text-fg-subtle">{{ title }}</p>
        <template v-for="entry in entries" :key="entry.id">
          <hr v-if="entry.separatorBefore" class="mx-1 my-1 border-0 border-t border-line" />
          <button
            type="button"
            :role="kind === 'radio' ? 'menuitemradio' : 'menuitem'"
            data-test="item-menu-entry"
            :data-id="entry.id"
            :aria-checked="kind === 'radio' ? (entry.checked ? 'true' : 'false') : undefined"
            :aria-disabled="entry.disabled ? 'true' : undefined"
            tabindex="-1"
            class="flex cursor-pointer items-center gap-2 rounded-md px-2.5 py-1.5 text-left text-sm text-fg hover:bg-elevated focus:bg-elevated focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-fg-muted aria-disabled:cursor-default aria-disabled:opacity-50 aria-disabled:hover:bg-transparent"
            @click="choose(entry)"
          >
            <span v-if="$slots.icon" class="flex w-4 shrink-0 justify-center" aria-hidden="true"><slot name="icon" :entry="entry" /></span>
            <span data-label class="flex-1">{{ entry.label }}</span>
            <span v-if="entry.hint" class="text-xs text-fg-subtle tabular-nums">{{ entry.hint }}</span>
            <svg v-if="entry.checked" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m5 12.5 4.5 4.5L19 7.5" /></svg>
          </button>
        </template>
      </div>
    </Teleport>
  </span>
</template>
