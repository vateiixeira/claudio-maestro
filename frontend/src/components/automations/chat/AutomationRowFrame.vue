<script setup lang="ts">
import { computed, ref, useId } from 'vue'

// The frame every automation line of a bot's chat shares: a status line `lead · name · status` with the mark of what started it, the
// time at the right and a fold that opens the details. The caller says what the line is; the frame only draws it.
export type AutomationMark = 'schedule' | 'deadline' | 'manual' | 'event'

const props = defineProps<{
  mark: AutomationMark
  lead: string
  name?: string | null
  status?: string | null
  /** The time at the right, already written (`18:30`). */
  time?: string | null
  /** A red cross on the mark. */
  failed?: boolean
  open: boolean
  /** The accessible name of the fold button, when the words on it are not enough. */
  label?: string
}>()
const emit = defineEmits<{ 'update:open': [value: boolean] }>()

const bodyId = `automation-row-${useId()}`
const toggle = ref<HTMLButtonElement | null>(null)
const summary = computed(() => [props.lead, props.name, props.status].filter((part) => part).join(', '))

// Esc folds an open line and gives the focus back to the button that opened it.
function onEsc(event: KeyboardEvent) {
  if (!props.open) return
  event.stopPropagation()
  emit('update:open', false)
  toggle.value?.focus()
}
</script>

<template>
  <div
    data-test="automation-row"
    :data-mark="mark"
    :data-open="open ? 'true' : 'false'"
    :data-failed="failed ? 'true' : undefined"
    class="flex flex-col gap-1.5 rounded-lg border border-line bg-card/60 px-3 py-1.5 text-[0.84375rem]"
    @keydown.esc="onEsc"
  >
    <div class="flex min-h-6 items-center gap-2">
      <button
        ref="toggle"
        type="button"
        data-test="automation-row-toggle"
        :aria-expanded="open"
        :aria-controls="bodyId"
        :aria-label="label"
        class="flex min-h-6 min-w-0 grow cursor-pointer items-center gap-2 rounded border-none bg-transparent p-0 text-left text-fg-muted hover:text-fg focus-visible:outline-2 focus-visible:outline-primary"
        @click="emit('update:open', !open)"
      >
        <span data-test="automation-mark" class="relative flex size-4 shrink-0 items-center justify-center text-fg-subtle" aria-hidden="true">
          <svg v-if="mark === 'schedule'" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9" /><path d="M12 7v5l3 2" /></svg>
          <svg v-else-if="mark === 'deadline'" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M6 3h12M6 21h12M7 3v3.5a5 5 0 0 0 2 4l3 1.5-3 1.5a5 5 0 0 0-2 4V21M17 3v3.5a5 5 0 0 1-2 4L12 12l3 1.5a5 5 0 0 1 2 4V21" /></svg>
          <svg v-else-if="mark === 'manual'" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m7 4 13 8-13 8z" /></svg>
          <svg v-else width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M13 2 4 14h7l-1 8 9-12h-7z" /></svg>
          <svg
            v-if="failed"
            data-test="automation-failed-mark"
            class="absolute -right-1 -bottom-1 text-diff-del-fg"
            width="9" height="9" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="4" stroke-linecap="round"
          ><path d="m6 6 12 12M18 6 6 18" /></svg>
        </span>
        <span data-test="automation-row-summary" class="min-w-0 grow truncate">{{ summary }}</span>
        <span v-if="time" data-test="automation-row-time" class="shrink-0 text-[0.8125rem] text-fg-subtle tabular-nums">{{ time }}</span>
        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" class="shrink-0 transition-transform" :class="open ? 'rotate-90' : ''" aria-hidden="true"><path d="m9 6 6 6-6 6" /></svg>
      </button>
      <slot name="aside" />
    </div>
    <p v-if="$slots.note" data-test="automation-row-note" class="m-0 pl-6 text-[0.8125rem] text-fg-muted [overflow-wrap:anywhere]"><slot name="note" /></p>
    <div v-if="open" :id="bodyId" data-test="automation-row-body" class="flex flex-col gap-2.5 border-t border-line pt-2 pl-6 text-fg">
      <slot />
    </div>
  </div>
</template>
