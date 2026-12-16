<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, useId, watch } from 'vue'
import { useRouter } from 'vue-router'
import { getTidyUp } from '../../../api/botRoutines'
import { dayAndMonth } from '../../../automations/when'
import { botSettingsRoute } from '../../../bots/routes'
import { minutesOf } from '../../../bots/routines'
import { fill } from '../../../bots/texts'
import {
  REVIEW_DONE, REVIEW_FILED, REVIEW_FILED_ONE, REVIEW_LEARNED, REVIEW_MERGED, REVIEW_MERGED_ONE, REVIEW_MOVED, REVIEW_MOVED_ONE,
  REVIEW_OPEN_HISTORY, REVIEW_REPLACED, REVIEW_SUBTITLE, REVIEW_SUBTITLE_ONE, REVIEW_TIDIED, REVIEW_TITLE, REVIEW_TITLE_NIGHT,
  REVIEW_UNDO, REVIEW_UNDO_FAILED, REVIEW_UNDO_NOTE, REVIEW_UNDONE,
} from '../../../bots/textsRoutineSettings'
import { useBotRoutinesStore } from '../../../stores/botRoutines'
import { useNoticeStore } from '../../../stores/notice'
import type { TidyUpView } from '../../../types/botRoutines'

// The review of the last tidy-up: what it learned from the chats and what it tidied, with the Undo. From the settings it is opened
// by "Revisar"; from the Home Chat (`fromChat`) it also offers to open the History of the memory. It reads the tidy-up when it opens,
// so what it shows is the last one at that moment.
const props = defineProps<{ botId: string; fromChat: boolean }>()
const emit = defineEmits<{ close: [] }>()

/** A tidy-up that ended before this hour is "last night's". */
const NIGHT_UNTIL_HOUR = 9

const routines = useBotRoutinesStore()
const notice = useNoticeStore()
const router = useRouter()
const titleId = useId()

const view = ref<TidyUpView | null>(routines.tidy[props.botId] ?? null)
// What the store learns later (the answer of the Undo) takes the place of what is shown.
watch(() => routines.tidy[props.botId], (next) => {
  if (next) view.value = next
})

const panel = ref<HTMLElement | null>(null)
const doneButton = ref<HTMLButtonElement | null>(null)
let previous: HTMLElement | null = null

onMounted(async () => {
  previous = document.activeElement instanceof HTMLElement ? document.activeElement : null
  // On the document, not on the panel: a click on the text sends focus to the body, and Esc and Tab must still work.
  document.addEventListener('keydown', onKeydown)
  await nextTick()
  doneButton.value?.focus()
  try {
    view.value = await getTidyUp(props.botId)
  } catch {
    // It keeps what the store had.
  }
})
onBeforeUnmount(() => {
  document.removeEventListener('keydown', onKeydown)
  previous?.focus()
})

function onKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape') {
    event.preventDefault()
    emit('close')
    return
  }
  if (event.key !== 'Tab' || !panel.value) return
  const items = [...panel.value.querySelectorAll<HTMLElement>('button:not([disabled])')]
  if (items.length === 0) return
  const first = items[0]!
  const last = items[items.length - 1]!
  if (!panel.value.contains(document.activeElement)) {
    event.preventDefault()
    ;(event.shiftKey ? last : first).focus()
  } else if (event.shiftKey && document.activeElement === first) {
    event.preventDefault()
    last.focus()
  } else if (!event.shiftKey && document.activeElement === last) {
    event.preventDefault()
    first.focus()
  }
}

const last = computed(() => view.value?.last ?? null)
const title = computed(() => (last.value && new Date(last.value.at).getHours() < NIGHT_UNTIL_HOUR ? REVIEW_TITLE_NIGHT : REVIEW_TITLE))
const subtitle = computed(() => {
  const summary = last.value
  if (!summary) return ''
  return fill(summary.chats === 1 ? REVIEW_SUBTITLE_ONE : REVIEW_SUBTITLE, {
    date: dayAndMonth(new Date(summary.at)), count: summary.chats, minutes: minutesOf(summary.tookMs),
  })
})

const learned = computed(() => last.value?.learned ?? [])
const tidied = computed(() => {
  const summary = last.value
  if (!summary) return []
  const lines: string[] = []
  if (summary.merged > 0) lines.push(fill(summary.merged === 1 ? REVIEW_MERGED_ONE : REVIEW_MERGED, { count: summary.merged }))
  for (const fact of summary.replaced) lines.push(fill(REVIEW_REPLACED, { fact }))
  for (const entry of summary.filed) lines.push(fill(entry.count === 1 ? REVIEW_FILED_ONE : REVIEW_FILED, { count: entry.count, topic: entry.topic }))
  if (summary.moved > 0) lines.push(fill(summary.moved === 1 ? REVIEW_MOVED_ONE : REVIEW_MOVED, { count: summary.moved }))
  return lines
})

const undone = computed(() => last.value?.undone === true)
const undoing = ref(false)
const canUndo = computed(() => !undone.value && last.value?.rowId != null && !undoing.value)

async function undo(): Promise<void> {
  const rowId = last.value?.rowId
  if (rowId == null || undoing.value) return
  undoing.value = true
  // The store shows the text of a refusal or of a failure itself; when it has none, this says so.
  const before = notice.shownCount
  try {
    const done = await routines.undo(props.botId, rowId)
    if (!done && notice.shownCount === before) notice.show(REVIEW_UNDO_FAILED)
  } finally {
    undoing.value = false
  }
}

function openHistory(): void {
  void router.push(botSettingsRoute(props.botId, 'memory'))
  emit('close')
}

const button = 'h-9 cursor-pointer rounded-lg border px-3.5 text-sm font-medium focus-visible:outline-2 focus-visible:outline-primary disabled:cursor-default disabled:opacity-50'
const groupTitle = 'm-0 font-mono text-xs tracking-[0.08em] text-fg-subtle uppercase'
</script>

<template>
  <Teleport to="body">
    <div class="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4" @mousedown.self.prevent>
      <section
        ref="panel"
        role="dialog"
        aria-modal="true"
        data-test="tidy-review"
        :aria-labelledby="titleId"
        class="flex max-h-full w-full max-w-[520px] flex-col gap-3.5 overflow-y-auto rounded-2xl border border-line-strong bg-panel p-5 shadow-2xl"
      >
        <div class="flex flex-col gap-0.5">
          <h2 :id="titleId" data-test="review-title" class="m-0 text-[1.0625rem] font-semibold tracking-[-0.015em] break-words">{{ title }}</h2>
          <p v-if="last" data-test="review-subtitle" class="m-0 text-xs text-fg-muted">{{ subtitle }}</p>
        </div>

        <section v-if="learned.length" class="flex flex-col gap-1.5">
          <h3 data-test="review-learned-title" :class="groupTitle">{{ REVIEW_LEARNED }}</h3>
          <ul data-test="review-learned" class="m-0 flex list-disc flex-col gap-1 pl-5 text-sm text-fg">
            <li v-for="(fact, index) in learned" :key="index" class="break-words">{{ fact }}</li>
          </ul>
        </section>

        <section v-if="tidied.length" class="flex flex-col gap-1.5">
          <h3 data-test="review-tidied-title" :class="groupTitle">{{ REVIEW_TIDIED }}</h3>
          <ul data-test="review-tidied" class="m-0 flex list-disc flex-col gap-1 pl-5 text-sm text-fg">
            <li v-for="(line, index) in tidied" :key="index" class="break-words">{{ line }}</li>
          </ul>
        </section>

        <p data-test="review-note" class="m-0 text-xs text-fg-muted">{{ undone ? REVIEW_UNDONE : REVIEW_UNDO_NOTE }}</p>

        <div class="flex flex-wrap justify-end gap-2">
          <button type="button" data-test="review-undo" :disabled="!canUndo" :class="[button, 'border-diff-del-fg/45 bg-transparent text-diff-del-fg hover:bg-diff-del-bg']" @click="undo">{{ REVIEW_UNDO }}</button>
          <button v-if="fromChat" type="button" data-test="review-open-history" :class="[button, 'border-line-strong bg-transparent text-fg hover:bg-card']" @click="openHistory">{{ REVIEW_OPEN_HISTORY }}</button>
          <button ref="doneButton" type="button" data-test="review-done" :class="[button, 'border-0 bg-primary font-semibold text-primary-fg hover:bg-primary-soft']" @click="emit('close')">{{ REVIEW_DONE }}</button>
        </div>
      </section>
    </div>
  </Teleport>
</template>
