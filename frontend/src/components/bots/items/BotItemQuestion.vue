<script setup lang="ts">
import { computed, nextTick, reactive, ref, watch } from 'vue'
import { renderMarkdown } from '../../../conversation/markdown'
import { isBareShortcut } from '../../../keyboardShortcutGuard'
import { fill } from '../../../bots/texts'
import {
  type AskPick, answerText, dropHeld, heldOf, heldPicks, holdPick, holdSkip, noteQuestion, orderedOptions, pickText, questionContext,
  questionLine, skippedLines,
} from '../../../bots/itemAsk'
import {
  ITEM_ASK_ANSWERED, ITEM_ASK_ANSWERED_COUNT, ITEM_ASK_CHANGE, ITEM_ASK_CHANGE_ANSWER, ITEM_ASK_NEXT, ITEM_ASK_NOT_SENT_YET, ITEM_ASK_OTHER,
  ITEM_ASK_OTHER_LABEL, ITEM_ASK_OTHER_TO_BOX, ITEM_ASK_RECOMMENDED, ITEM_ASK_REPLACED, ITEM_ASK_REPLACED_BY_NEWER, ITEM_ASK_SEND,
  ITEM_ASK_SEND_OTHER, ITEM_ASK_SENDING, ITEM_ASK_SKIPPED, ITEM_ASK_SUGGESTED, ITEM_ASK_YOUR_ANSWER, NEEDS_SKIP,
} from '../../../bots/textsItems'
import type { BotItem, BotItemDecision, BotItemQuestionView } from '../../../types/api'

// What the bot asked an item in Needs you, and the answers: a row per quick reply (the recommended one first), "Outra…" for the
// person's own words, and, with several decisions, one step at a time. The last answer sends them all as one comment, whose
// text the backend matches to the lines (`items_store.open_ask`); this component only emits it (`answer`), the screen sends it.
// What the person picked and has not sent is kept per item and question in `bots/itemAsk.ts`, so a new question of the bot (the
// 409 `item_changed` of the send, then the screen reading the item again) leaves it where it was, unsent.
const props = defineProps<{
  item: BotItem
  /** The name of the bot that asked. */
  botName: string
  /** The answer cannot be sent now (a send in flight, the bot paused). */
  disabled: boolean
}>()
const emit = defineEmits<{
  /** `text` is the answer; `answers` the event of the question it answers (`e41`); `skipped` the lines left open. */
  answer: [answer: { text: string; answers: string; skipped: string[] }]
  /** The person wants to answer in the comment box (to attach images). */
  toBox: []
}>()

const root = ref<HTMLElement | null>(null)
const question = computed(() => props.item.question)
const eventId = computed(() => question.value?.eventId ?? '')
const decisions = computed<BotItemDecision[]>(() => question.value?.decisions ?? [])
/** Indices of the decisions that still wait for an answer (the full view says which; the summaries have no `open`). */
const open = computed(() => (question.value?.open ?? decisions.value.map((_, index) => index)).filter((index) => index < decisions.value.length))
const held = computed(() => heldOf(props.item.uid, eventId.value))
const context = computed(() => (question.value ? questionContext(question.value.text, decisions.value) : ''))

const isDecided = (index: number) => pickText(held.value.picks[index]) !== '' || held.value.skips.includes(index)
const pending = computed(() => open.value.filter((index) => !isDecided(index)))
// Taken back with "Alterar": its rows show again, with what was picked.
const reopened = ref<number | null>(null)
// A single open decision stays on screen after the pick (a send that did not go through is retried by picking again); with
// several, each one folds into a line and the next shows.
const shown = computed<number | null>(() => {
  if (reopened.value !== null && open.value.includes(reopened.value)) return reopened.value
  return pending.value[0] ?? (open.value.length === 1 ? (open.value[0] ?? null) : null)
})
const shownDecision = computed(() => (shown.value === null ? null : (decisions.value[shown.value] ?? null)))
const shownOptions = computed(() => (shownDecision.value ? orderedOptions(shownDecision.value) : []))
const folded = computed(() => open.value.filter((index) => index !== shown.value && isDecided(index)))
const isLast = computed(() => pending.value.every((index) => index === shown.value))
const answered = computed(() => decisions.value.length - open.value.length + open.value.filter((index) => pickText(held.value.picks[index]) !== '').length)
const anyPick = computed(() => open.value.some((index) => pickText(held.value.picks[index]) !== ''))

// What is being typed or ticked in a decision and not picked yet.
const checks = reactive<Record<number, string[]>>({})
const drafts = reactive<Record<number, string>>({})
const otherOpen = reactive<Record<number, boolean>>({})
function clearLocal(index?: number) {
  const indices = index === undefined ? [...Object.keys(checks), ...Object.keys(drafts), ...Object.keys(otherOpen)].map(Number) : [index]
  for (const at of indices) {
    delete checks[at]
    delete drafts[at]
    delete otherOpen[at]
  }
}

/** What the held pick of a decision ticks and types, to show it again when the person changes it. */
function splitPick(index: number): { labels: string[]; other: string } {
  const decision = decisions.value[index]
  const pick = held.value.picks[index]
  if (!decision || pick === undefined) return { labels: [], other: '' }
  const known = new Set(decision.options.map((option) => option.label))
  const words = typeof pick === 'string' ? [pick] : pick
  const labels = words.filter((word) => known.has(word))
  return { labels, other: words.filter((word) => !known.has(word)).join(', ') }
}
const checkedOf = (index: number) => checks[index] ?? splitPick(index).labels
const draftOf = (index: number) => drafts[index] ?? splitPick(index).other
const otherShown = (index: number) => otherOpen[index] === true || draftOf(index) !== ''
const currentPick = (index: number) => pickText(held.value.picks[index])

// --- The question was replaced by a newer one ------------------------------------------------------

// One rule, on mounting and while mounted: the notice shows when the person had picked something for the question that was replaced.
function replacedWithPicks(uid: string, was: BotItemQuestionView | null): BotItemQuestionView | null {
  if (!was) return null
  const answers = heldOf(uid, was.eventId)
  return Object.keys(answers.picks).length > 0 || answers.skips.length > 0 ? was : null
}
/** The question the bot replaced, shown muted while the person reads the new one. */
const replaced = ref<BotItemQuestionView | null>(replacedWithPicks(props.item.uid, noteQuestion(props.item.uid, props.item.question ?? null)))
const replacedLines = computed(() => {
  const old = replaced.value
  if (!old) return []
  const picks = heldOf(props.item.uid, old.eventId).picks
  const all = old.decisions ?? []
  const lines: string[] = []
  all.forEach((decision, index) => {
    const words = pickText(picks[index])
    if (words) lines.push(all.length === 1 ? words : `${questionLine(decision.prompt)} → ${words}`)
  })
  return lines
})
// Another question of the item, or the instance reused for another item: what was local to the old one goes.
watch([() => props.item.uid, eventId], ([uid, now], [oldUid, before]) => {
  const was = noteQuestion(uid, question.value ?? null)
  reopened.value = null
  submitted.value = false
  clearLocal()
  if (!now && uid === oldUid) {
    // The question went away (answered or closed): nothing is held for it any more.
    if (before) dropHeld(uid, before)
    if (replaced.value) dropHeld(uid, replaced.value.eventId)
  }
  replaced.value = now ? replacedWithPicks(uid, was) : null
})

// --- Answering -------------------------------------------------------------------------------------

// Between the click and the screen turning `disabled` on, and until it turns it off.
const submitted = ref(false)
const sending = computed(() => submitted.value && props.disabled)
watch(() => props.disabled, (off) => {
  if (!off) submitted.value = false
})

function send() {
  const current = question.value
  if (!current || props.disabled) return
  const picks = heldPicks(held.value, open.value)
  const text = answerText(decisions.value, picks)
  if (!text) return
  // The backend closes the whole question when an answer carries `skipped`, so every line left without an answer goes in it, as
  // in the Orca: the question leaves the screen with the send, and one left open in the backend would take the next comment as its answer.
  const skipped = skippedLines(decisions.value, open.value, picks)
  submitted.value = true
  setTimeout(() => {
    if (!props.disabled) submitted.value = false
  }, 0)
  emit('answer', { text, answers: current.eventId, skipped })
}

// After a step folds, the focus goes on to the next rows (the button that had it is gone).
function refocus(hadFocus: boolean) {
  if (!hadFocus) return
  void nextTick(() => {
    const node = root.value?.querySelector<HTMLElement>('[data-test="ask-option"], [data-test="ask-footer-send"], [data-test="ask-change"]')
    node?.focus({ preventScroll: true })
  })
}
const hasFocus = () => !!root.value && root.value.contains(document.activeElement)

function settle(index: number, hadFocus: boolean) {
  reopened.value = null
  clearLocal(index)
  if (pending.value.length === 0 && anyPick.value) send()
  else refocus(hadFocus)
}

function choose(index: number, pick: AskPick) {
  if (props.disabled) return
  const clean = typeof pick === 'string' ? pick.trim() : pick.map((word) => word.trim()).filter(Boolean)
  if (pickText(clean) === '') return
  const hadFocus = hasFocus()
  holdPick(props.item.uid, eventId.value, index, clean)
  settle(index, hadFocus)
}

function skip(index: number) {
  if (props.disabled) return
  const hadFocus = hasFocus()
  holdSkip(props.item.uid, eventId.value, index)
  settle(index, hadFocus)
}

function change(index: number) {
  if (props.disabled) return
  reopened.value = index
  refocus(true)
}

function toggle(index: number, label: string) {
  if (props.disabled) return
  const now = checkedOf(index)
  checks[index] = now.includes(label) ? now.filter((word) => word !== label) : [...now, label]
}

function commitMulti(index: number) {
  const decision = decisions.value[index]
  if (!decision) return
  const ticked = new Set(checkedOf(index))
  const picks = [...decision.options.map((option) => option.label).filter((label) => ticked.has(label)), draftOf(index).trim()]
  choose(index, picks)
}
const canCommit = (index: number) => checkedOf(index).length > 0 || draftOf(index).trim() !== ''

function pickOption(index: number, label: string) {
  if (decisions.value[index]?.multi) toggle(index, label)
  else choose(index, label)
}

const field = ref<HTMLInputElement | null>(null)
function openOther(index: number) {
  otherOpen[index] = true
  void nextTick(() => field.value?.focus())
}

function onOtherKey(index: number, event: KeyboardEvent) {
  if (event.key !== 'Enter' || event.isComposing) return
  event.preventDefault()
  if (event.shiftKey || event.altKey) {
    emit('toBox')
    return
  }
  const decision = decisions.value[index]
  if (!decision) return
  if (decision.multi) {
    if (canCommit(index)) commitMulti(index)
    return
  }
  const words = draftOf(index).trim()
  if (words) {
    choose(index, words)
    return
  }
  const recommended = orderedOptions(decision).find((option) => option.recommended)
  if (recommended) choose(index, recommended.label)
}

function foldedAnswer(index: number): string {
  return pickText(held.value.picks[index])
}

defineExpose({
  /** 1 to 9 pick the row (or tick it) and the one after the last opens "Outra…"; bare keys outside a field only. `true` when used. */
  handleKey(event: KeyboardEvent): boolean {
    if (!question.value || props.disabled || event.repeat || !/^[1-9]$/.test(event.key) || !isBareShortcut(event, event.key, { within: root.value })) return false
    const at = Number(event.key) - 1
    if (decisions.value.length === 0) {
      if (at !== 0) return false
      event.preventDefault()
      emit('toBox')
      return true
    }
    const index = shown.value
    if (index === null) return false
    const option = shownOptions.value[at]
    if (option) {
      event.preventDefault()
      pickOption(index, option.label)
      return true
    }
    if (at === shownOptions.value.length) {
      event.preventDefault()
      openOther(index)
      return true
    }
    return false
  },
})

const KEY = 'inline-flex h-5 min-w-5 shrink-0 items-center justify-center rounded-[5px] border border-line-strong px-1 font-mono text-[0.6875rem] text-fg-muted'
const ROW = 'flex min-h-8 w-full cursor-pointer items-center gap-2 rounded-lg border-0 bg-transparent px-2 py-1 text-left text-sm text-fg hover:bg-card focus-visible:outline-2 focus-visible:outline-primary disabled:cursor-default disabled:opacity-50 disabled:hover:bg-transparent'
const BUTTON = 'h-8 shrink-0 cursor-pointer rounded-lg border border-line-strong bg-transparent px-3 text-sm font-medium text-fg hover:bg-card focus-visible:outline-2 focus-visible:outline-primary disabled:cursor-default disabled:opacity-50 disabled:hover:bg-transparent'
const PRIMARY = 'h-8 shrink-0 cursor-pointer rounded-lg border-0 bg-primary px-3 text-sm font-medium text-primary-fg hover:opacity-90 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary disabled:cursor-default disabled:opacity-40 disabled:hover:opacity-40'
</script>

<template>
  <div
    v-if="question"
    ref="root"
    data-test="item-question"
    :data-bot="botName"
    class="flex flex-col gap-1.5"
  >
    <p v-if="replaced" role="status" data-test="ask-replaced" class="m-0 text-sm font-medium text-secondary">{{ ITEM_ASK_REPLACED }}</p>
    <div v-if="replaced" data-test="ask-replaced-old" class="rounded-lg border border-line px-3 py-2 text-sm text-fg-muted">
      <p class="m-0 text-xs text-fg-subtle">{{ ITEM_ASK_REPLACED_BY_NEWER }}</p>
      <p v-if="replacedLines.length === 0" class="m-0 mt-1 line-clamp-2">{{ replaced.gist }}</p>
      <p v-for="line in replacedLines" :key="line" class="m-0 mt-1 whitespace-pre-line">{{ line }} <span class="text-fg-subtle">· {{ ITEM_ASK_NOT_SENT_YET }}</span></p>
    </div>

    <!-- No quick replies: the bot's words, and the answer goes in the comment box. -->
    <template v-if="decisions.length === 0">
      <div class="markdown text-sm" v-html="renderMarkdown(question.text)" />
      <button type="button" data-test="ask-your-answer" :class="[ROW, 'text-fg-muted']" :disabled="disabled" @click="emit('toBox')">
        <kbd :class="KEY">1</kbd>
        <span class="min-w-0 flex-1 truncate">{{ ITEM_ASK_YOUR_ANSWER }}</span>
      </button>
    </template>

    <template v-else>
      <div v-if="context" class="markdown text-sm" v-html="renderMarkdown(context)" />

      <div
        v-for="index in folded"
        :key="`${eventId}:${index}`"
        data-test="ask-folded"
        class="flex min-h-8 items-baseline gap-2 rounded-lg px-2 py-1 text-sm"
      >
        <span class="min-w-0 flex-1 [overflow-wrap:anywhere]">
          <span class="text-fg-muted">{{ questionLine(decisions[index]!.prompt) }}</span>
          <template v-if="foldedAnswer(index)"> <span aria-hidden="true" class="text-fg-subtle">→</span> <span class="whitespace-pre-line text-fg">{{ foldedAnswer(index) }}</span></template>
        </span>
        <span class="shrink-0 text-xs text-fg-subtle">{{ foldedAnswer(index) ? ITEM_ASK_ANSWERED : ITEM_ASK_SKIPPED }}</span>
        <button
          type="button"
          data-test="ask-change"
          :class="[BUTTON, 'h-6 px-2 text-xs']"
          :disabled="disabled"
          :aria-label="fill(ITEM_ASK_CHANGE_ANSWER, { question: questionLine(decisions[index]!.prompt), answer: foldedAnswer(index) || ITEM_ASK_SKIPPED })"
          @click="change(index)"
        >{{ ITEM_ASK_CHANGE }}</button>
      </div>

      <div
        v-if="shownDecision && shown !== null"
        :key="`${eventId}:${shown}`"
        role="group"
        :aria-label="questionLine(shownDecision.prompt)"
        data-test="ask-decision"
        class="rounded-xl border border-line bg-panel p-1.5"
      >
        <div class="markdown px-2 pb-1 pt-0.5 text-sm font-semibold" v-html="renderMarkdown(shownDecision.prompt)" />

        <button
          v-for="(option, at) in shownOptions"
          :key="option.label"
          type="button"
          data-test="ask-option"
          :class="ROW"
          :disabled="disabled"
          :title="option.detail ? `${option.label}\n${option.detail}` : option.label"
          :role="shownDecision.multi ? 'checkbox' : undefined"
          :aria-checked="shownDecision.multi ? checkedOf(shown).includes(option.label) : undefined"
          :aria-pressed="!shownDecision.multi && currentPick(shown) === option.label ? true : undefined"
          @click="pickOption(shown, option.label)"
        >
          <kbd v-if="at < 9" :class="KEY" aria-hidden="true">{{ at + 1 }}</kbd>
          <span
            v-if="shownDecision.multi"
            aria-hidden="true"
            class="inline-flex size-3.5 shrink-0 items-center justify-center rounded-[4px] border"
            :class="checkedOf(shown).includes(option.label) ? 'border-primary bg-primary text-primary-fg' : 'border-line-strong bg-transparent'"
          >
            <svg v-if="checkedOf(shown).includes(option.label)" width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3.5" stroke-linecap="round" stroke-linejoin="round"><path d="M20 6 9 17l-5-5" /></svg>
          </span>
          <span class="min-w-0 flex-1">
            <span data-test="ask-option-label" class="[overflow-wrap:anywhere]">{{ option.label }}</span>
            <span v-if="option.detail" class="ml-2 text-xs text-fg-subtle">{{ option.detail }}</span>
          </span>
          <template v-if="option.recommended">
            <span class="shrink-0 text-xs text-fg-subtle">{{ ITEM_ASK_RECOMMENDED }}</span>
            <svg role="img" :aria-label="ITEM_ASK_SUGGESTED" width="14" height="14" viewBox="0 0 24 24" fill="currentColor" class="shrink-0 text-primary"><path d="m12 2.5 2.9 6.1 6.6.8-4.9 4.6 1.3 6.6L12 17.3l-5.9 3.3 1.3-6.6L2.5 9.4l6.6-.8z" /></svg>
          </template>
          <svg v-else-if="!shownDecision.multi && currentPick(shown) === option.label" aria-hidden="true" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" class="shrink-0 text-primary"><path d="M20 6 9 17l-5-5" /></svg>
        </button>

        <button
          type="button"
          data-test="ask-other-row"
          :class="[ROW, 'text-fg-muted']"
          :disabled="disabled"
          :aria-expanded="otherShown(shown) ? 'true' : 'false'"
          @click="openOther(shown)"
        >
          <kbd v-if="shownOptions.length < 9" :class="KEY" aria-hidden="true">{{ shownOptions.length + 1 }}</kbd>
          <span class="min-w-0 flex-1 truncate">{{ ITEM_ASK_OTHER }}</span>
        </button>

        <div v-if="otherShown(shown)" class="flex flex-col gap-1 px-2 pb-1 pt-0.5">
          <div class="flex items-center gap-2">
            <input
              ref="field"
              type="text"
              data-test="ask-other-input"
              :value="draftOf(shown)"
              :disabled="disabled"
              :placeholder="ITEM_ASK_YOUR_ANSWER"
              :aria-label="ITEM_ASK_OTHER_LABEL"
              :title="ITEM_ASK_OTHER_TO_BOX"
              class="h-8 min-w-0 flex-1 rounded-lg border border-line-strong bg-card px-2 text-sm text-fg placeholder:text-fg-subtle focus-visible:outline-2 focus-visible:outline-primary"
              @input="drafts[shown] = ($event.target as HTMLInputElement).value"
              @keydown="onOtherKey(shown, $event)"
            >
            <button
              v-if="!shownDecision.multi"
              type="button"
              data-test="ask-send-other"
              :class="PRIMARY"
              :disabled="disabled || draftOf(shown).trim() === ''"
              @click="choose(shown, draftOf(shown))"
            >{{ ITEM_ASK_SEND_OTHER }}</button>
          </div>
          <p class="m-0 text-xs text-fg-subtle">{{ ITEM_ASK_OTHER_TO_BOX }}</p>
        </div>

        <div class="flex items-center justify-end gap-2 px-2 pb-0.5 pt-1">
          <button
            v-if="open.length > 1"
            type="button"
            data-test="ask-skip"
            :class="BUTTON"
            :disabled="disabled"
            @click="skip(shown)"
          >{{ NEEDS_SKIP }}</button>
          <button
            v-if="shownDecision.multi"
            type="button"
            data-test="ask-multi-action"
            :class="PRIMARY"
            :disabled="disabled || !canCommit(shown)"
            @click="commitMulti(shown)"
          >{{ isLast ? (sending ? ITEM_ASK_SENDING : ITEM_ASK_SEND) : ITEM_ASK_NEXT }}</button>
        </div>
      </div>

      <div v-if="open.length > 1" class="flex items-center gap-2 px-2">
        <span data-test="ask-count" class="min-w-0 flex-1 truncate text-xs text-fg-muted">{{ fill(ITEM_ASK_ANSWERED_COUNT, { count: answered, total: decisions.length }) }}</span>
        <button
          type="button"
          data-test="ask-footer-send"
          :class="PRIMARY"
          :disabled="disabled || !anyPick"
          :aria-busy="sending ? 'true' : undefined"
          @click="send"
        >{{ sending ? ITEM_ASK_SENDING : ITEM_ASK_SEND }}</button>
      </div>
      <p v-else-if="sending" role="status" data-test="ask-sending" class="m-0 px-2 text-xs text-fg-muted">{{ ITEM_ASK_SENDING }}</p>
    </template>
  </div>
</template>
