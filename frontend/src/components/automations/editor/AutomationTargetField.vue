<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, useId, watch } from 'vue'
import {
  EDITOR_TARGET, EDITOR_TARGET_EMPTY, EDITOR_TARGET_PLACEHOLDER, EDITOR_TARGET_SEARCH,
} from '../../../automations/textsEditor'

// "Bot ou projeto": a field that opens a short list with a search. The list grows in the page (it is not a floating panel),
// so the scroll of the dialog never clips it. `disabled` is for an automation that is being edited and cannot change its bot.

export interface TargetOption {
  /** `bot:<id>` or `project:<id>`. */
  value: string
  label: string
  kind: 'bot' | 'project'
}

const props = defineProps<{ modelValue: string; options: TargetOption[]; disabled?: boolean }>()
const emit = defineEmits<{ 'update:modelValue': [value: string] }>()

const open = ref(false)
const query = ref('')
const root = ref<HTMLElement | null>(null)
const trigger = ref<HTMLButtonElement | null>(null)
const search = ref<HTMLInputElement | null>(null)
const listId = useId()
/** The option the arrows are on (the one Enter picks), by its place in the shown list. */
const active = ref(0)

const fold = (text: string) => text.normalize('NFD').replace(/\p{M}/gu, '').toLowerCase()
const shown = computed(() => {
  const wanted = fold(query.value.trim())
  return wanted === '' ? props.options : props.options.filter((option) => fold(option.label).includes(wanted))
})
const activeId = (index: number) => `${listId}-option-${index}`
watch(shown, () => { active.value = 0 })
const current = computed(() => props.options.find((option) => option.value === props.modelValue))

async function show(): Promise<void> {
  if (props.disabled) return
  open.value = true
  query.value = ''
  active.value = Math.max(0, props.options.findIndex((option) => option.value === props.modelValue))
  await nextTick()
  search.value?.focus()
}

function hide(refocus: boolean): void {
  open.value = false
  if (refocus) trigger.value?.focus()
}

function choose(value: string): void {
  emit('update:modelValue', value)
  hide(true)
}

function onDocumentPointer(event: MouseEvent): void {
  if (open.value && !root.value?.contains(event.target as Node)) hide(false)
}
watch(open, (isOpen) => {
  if (isOpen) document.addEventListener('mousedown', onDocumentPointer)
  else document.removeEventListener('mousedown', onDocumentPointer)
})
onBeforeUnmount(() => document.removeEventListener('mousedown', onDocumentPointer))

function onKey(event: KeyboardEvent): void {
  if (event.key === 'Escape' && open.value) {
    // The dialog closes on Esc too; this one only closes the list.
    event.preventDefault()
    event.stopPropagation()
    hide(true)
  } else if (event.key === 'Enter' && event.target === search.value) {
    event.preventDefault()
    event.stopPropagation()
    const chosen = shown.value[active.value]
    if (chosen) choose(chosen.value)
  } else if ((event.key === 'ArrowDown' || event.key === 'ArrowUp') && open.value && event.target === search.value) {
    event.preventDefault()
    const last = shown.value.length - 1
    if (last >= 0) active.value = Math.min(last, Math.max(0, active.value + (event.key === 'ArrowDown' ? 1 : -1)))
    // The list scrolls: keep the active option in view (jsdom has no `scrollIntoView`).
    void nextTick(() => document.getElementById(activeId(active.value))?.scrollIntoView?.({ block: 'nearest' }))
  }
}
</script>

<template>
  <div ref="root" class="flex flex-col gap-1" @keydown="onKey">
    <span class="text-xs text-fg-subtle">{{ EDITOR_TARGET }}</span>
    <button
      ref="trigger"
      type="button"
      data-test="editor-target"
      :aria-label="EDITOR_TARGET"
      aria-haspopup="listbox"
      :aria-expanded="open"
      :aria-controls="open ? listId : undefined"
      :disabled="disabled"
      class="flex h-9 w-full cursor-pointer items-center justify-between gap-2 rounded-md border border-line bg-transparent px-2.5 text-left text-sm hover:bg-card focus-visible:outline-2 focus-visible:outline-primary disabled:cursor-default disabled:opacity-60 disabled:hover:bg-transparent"
      :class="current ? 'text-fg' : 'text-fg-subtle'"
      @click="open ? hide(false) : show()"
    >
      <span class="min-w-0 truncate">{{ current?.label ?? EDITOR_TARGET_PLACEHOLDER }}</span>
      <svg v-if="!disabled" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" class="shrink-0 text-fg-subtle"><path d="m6 9 6 6 6-6" /></svg>
    </button>
    <div v-if="open" data-test="editor-target-panel" class="flex flex-col gap-1 rounded-lg border border-line-strong bg-card p-1">
      <input
        ref="search"
        v-model="query"
        type="text"
        role="combobox"
        aria-expanded="true"
        :aria-controls="listId"
        :aria-activedescendant="shown.length > 0 ? activeId(active) : undefined"
        data-test="editor-target-search"
        :placeholder="EDITOR_TARGET_SEARCH"
        :aria-label="EDITOR_TARGET_SEARCH"
        autocomplete="off"
        class="h-8 w-full rounded-md border border-line bg-elevated px-2 text-sm text-fg placeholder:text-fg-subtle focus-visible:outline-2 focus-visible:outline-primary"
      />
      <ul :id="listId" role="listbox" :aria-label="EDITOR_TARGET" class="m-0 flex max-h-48 list-none flex-col overflow-y-auto p-0">
        <li v-for="(option, index) in shown" :id="activeId(index)" :key="option.value" role="option" :aria-selected="option.value === modelValue" class="list-none">
          <button
            type="button"
            data-test="editor-target-option"
            :data-value="option.value"
            tabindex="-1"
            class="flex w-full cursor-pointer items-center rounded-md border-0 bg-transparent px-2 py-1.5 text-left text-sm text-fg hover:bg-elevated focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-fg-muted"
            :class="[option.value === modelValue ? 'font-semibold' : '', index === active ? 'bg-elevated' : '']"
            @click="choose(option.value)"
          >{{ option.label }}</button>
        </li>
        <li v-if="shown.length === 0" data-test="editor-target-empty" class="list-none px-2 py-1.5 text-sm text-fg-subtle">{{ EDITOR_TARGET_EMPTY }}</li>
      </ul>
    </div>
  </div>
</template>
