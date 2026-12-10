<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { type CommentDraft, type SendResult, newRequestId } from '../../../bots/itemComments'
import { fill } from '../../../bots/texts'
import {
  ITEM_COMMENT_ADD, ITEM_COMMENT_HIDE_REPLYING, ITEM_COMMENT_LABEL, ITEM_COMMENT_REPLY_OR_PICK, ITEM_COMMENT_REPLY_TO,
  ITEM_COMMENT_REPLYING_TO, ITEM_COMMENT_REPLYING_TO_SHOW, ITEM_COMMENT_SHOW_QUESTION, ITEM_COMMENT_SUBMIT,
} from '../../../bots/textsItems'
import { ITEM_COMMENT_ATTACH, ITEM_COMMENT_REMOVE_IMAGE } from '../../../bots/textsItemsView'
import { COMMENT_IMAGE_LIMITS, type DraftImage, IMAGE_TYPES, attachImages, filesFrom, formatSize } from '../../../conversation/images'
import type { BotItem } from '../../../types/api'

// The comment box at the foot of the item page. Enter sends and Shift+Enter breaks the line (not while an IME composes);
// images come by paste, drop or the clip, within the limits of a comment (20, 50 MB each, 64 MB together): what does not fit is
// refused with the reason and the rest stays, with the text. While the bot asks, the comment answers the question, and the strip
// "Respondando a:" says so; hiding the strip makes the comment a note of its own (`plain`).
//
// The page does the sending (`send`) and says what became of it: the box empties when the comment went (or waits in the Activity as
// "Não enviado") and keeps everything when the backend refused it.
const props = defineProps<{
  item: BotItem
  /** The bot that asked, for the text "Responder a …". */
  botName: string
  /** The person asked, in the question, to answer here (to attach images). */
  replying: boolean
  /** Why nothing can be sent now (the bot is paused, the bots are off); null when it can. */
  blocked: string | null
  send: (draft: CommentDraft) => Promise<SendResult>
}>()

const text = ref('')
const images = ref<DraftImage[]>([])
const problem = ref<string | null>(null)
const sending = ref(false)
const textarea = ref<HTMLTextAreaElement | null>(null)
const fileInput = ref<HTMLInputElement | null>(null)

const question = computed(() => props.item.question)
const placeholder = computed(() => {
  if (!question.value) return ITEM_COMMENT_ADD
  return props.replying ? fill(ITEM_COMMENT_REPLY_TO, { name: props.botName }) : ITEM_COMMENT_REPLY_OR_PICK
})

// The strip: hidden, the comment answers nothing. A new question brings it back.
const stripHidden = ref(false)
watch(() => question.value?.eventId, () => { stripHidden.value = false })
const gist = computed(() => {
  const line = question.value?.gist ?? ''
  return line.length > 80 ? `${line.slice(0, 79)}…` : line
})

// The question the draft answers is the one on screen when the person started to write: if the bot asks something newer meanwhile,
// the backend refuses the comment and the person sees why. After a refusal the draft follows the question now on screen.
let draftAnswers: string | null = null
const hasDraft = computed(() => text.value.trim() !== '' || images.value.length > 0)
watch(hasDraft, (has) => { draftAnswers = has && !stripHidden.value ? (question.value?.eventId ?? null) : null }, { flush: 'sync' })

const canSend = computed(() => hasDraft.value && !sending.value && !props.blocked)

function resize() {
  const el = textarea.value
  if (!el) return
  el.style.height = 'auto'
  el.style.height = `${Math.min(el.scrollHeight, 200)}px`
}

async function addFiles(files: File[]) {
  if (!files.length) return
  const { error } = await attachImages(() => images.value, files, COMMENT_IMAGE_LIMITS)
  problem.value = error
}

function removeImage(id: number) {
  images.value = images.value.filter((image) => image.id !== id)
}

function onPick(event: Event) {
  const input = event.target as HTMLInputElement
  const files = Array.from(input.files ?? [])
  input.value = ''
  void addFiles(files)
}

function onPaste(event: ClipboardEvent) {
  const files = filesFrom(event.clipboardData)
  if (!files.length) return
  event.preventDefault()
  void addFiles(files)
}

function onDrop(event: DragEvent) {
  const files = filesFrom(event.dataTransfer)
  if (!files.length) return
  event.preventDefault()
  event.stopPropagation()
  void addFiles(files)
}

async function submit() {
  if (!canSend.value) return
  sending.value = true
  const plain = !!question.value && stripHidden.value
  const draft: CommentDraft = {
    text: text.value.trim(),
    images: [...images.value],
    answers: plain ? null : (draftAnswers ?? question.value?.eventId ?? null),
    plain,
    requestId: newRequestId(),
  }
  let result: SendResult = 'kept'
  try {
    result = await props.send(draft)
  } finally {
    sending.value = false
  }
  if (result === 'kept') {
    draftAnswers = null
    return
  }
  text.value = ''
  images.value = []
  problem.value = null
  await nextTick()
  resize()
}

function onKeydown(event: KeyboardEvent) {
  if (event.key !== 'Enter' || event.shiftKey || event.isComposing || event.keyCode === 229) return
  event.preventDefault()
  void submit()
}

defineExpose({ focus: () => textarea.value?.focus() })
</script>

<template>
  <div data-test="comment-box" class="flex flex-col gap-2" @dragover.prevent @drop="onDrop">
    <p v-if="blocked" data-test="comment-blocked" role="alert" class="m-0 text-sm text-fg-muted">{{ blocked }}</p>
    <p v-if="problem" data-test="comment-problem" role="alert" class="m-0 text-sm text-diff-del-fg">{{ problem }}</p>
    <div v-if="question" class="flex min-w-0 items-center gap-2 text-xs text-fg-muted">
      <div v-if="!stripHidden" data-test="replying-strip" class="flex min-w-0 grow items-center gap-1.5 rounded-md border-l-2 border-secondary bg-card px-2 py-1">
        <span class="shrink-0">{{ ITEM_COMMENT_REPLYING_TO }}</span>
        <span class="min-w-0 truncate text-fg">{{ gist }}</span>
        <button
          type="button"
          data-test="replying-hide"
          class="ml-auto shrink-0 cursor-pointer rounded border-0 bg-transparent px-1 text-xs text-fg-muted hover:text-fg hover:underline focus-visible:outline-2 focus-visible:outline-primary"
          @click="stripHidden = true"
        >{{ ITEM_COMMENT_HIDE_REPLYING }}</button>
      </div>
      <button
        v-else
        type="button"
        data-test="replying-show"
        :aria-label="fill(ITEM_COMMENT_REPLYING_TO_SHOW, { question: gist })"
        class="cursor-pointer rounded border-0 bg-transparent p-0 text-xs text-info-soft hover:underline focus-visible:outline-2 focus-visible:outline-primary"
        @click="stripHidden = false"
      >{{ ITEM_COMMENT_SHOW_QUESTION }}</button>
    </div>
    <div v-if="images.length" class="flex flex-wrap gap-2">
      <div v-for="image in images" :key="image.id" data-test="comment-draft-image" class="flex items-center gap-2 rounded-lg border border-line-strong bg-card p-1.5">
        <img :src="image.url" alt="" class="size-9 rounded-md bg-line object-cover" />
        <div class="flex min-w-0 flex-col">
          <span class="max-w-32 truncate text-xs font-medium">{{ image.name }}</span>
          <span class="text-xs text-fg-subtle">{{ formatSize(image.size) }}</span>
        </div>
        <button
          type="button"
          :aria-label="fill(ITEM_COMMENT_REMOVE_IMAGE, { name: image.name })"
          class="flex size-8 cursor-pointer items-center justify-center rounded-md border-0 bg-transparent text-fg-muted hover:bg-elevated hover:text-fg focus-visible:outline-2 focus-visible:outline-primary"
          @click="removeImage(image.id)"
        >
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><line x1="6" y1="6" x2="18" y2="18" /><line x1="18" y1="6" x2="6" y2="18" /></svg>
        </button>
      </div>
    </div>
    <div class="rounded-xl border border-line-strong bg-panel focus-within:border-fg-muted">
      <textarea
        ref="textarea"
        v-model="text"
        rows="1"
        :placeholder="placeholder"
        :aria-label="ITEM_COMMENT_LABEL"
        class="block max-h-[200px] min-h-[44px] w-full resize-none border-none bg-transparent px-3 py-3 font-sans text-sm leading-normal text-fg outline-none"
        @input="resize"
        @keydown="onKeydown"
        @paste="onPaste"
      />
      <div class="flex items-center gap-1 px-2 pt-0.5 pb-2">
        <input ref="fileInput" type="file" :accept="IMAGE_TYPES.join(',')" multiple tabindex="-1" class="hidden" @change="onPick" />
        <button
          type="button"
          data-test="comment-attach"
          :aria-label="ITEM_COMMENT_ATTACH"
          :title="ITEM_COMMENT_ATTACH"
          class="flex size-8 cursor-pointer items-center justify-center rounded-lg border-none bg-transparent text-fg-muted hover:bg-elevated hover:text-fg focus-visible:outline-2 focus-visible:outline-primary"
          @click="fileInput?.click()"
        >
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 12.5l-8.6 8.6a5 5 0 0 1-7.1-7.1l9-9a3.3 3.3 0 0 1 4.7 4.7l-9 9a1.7 1.7 0 0 1-2.4-2.4l8.3-8.3" /></svg>
        </button>
        <button
          type="button"
          data-test="comment-submit"
          :disabled="!canSend"
          class="ml-auto h-8 shrink-0 cursor-pointer rounded-lg border-none bg-primary px-3.5 text-sm font-semibold text-primary-fg focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary disabled:cursor-default disabled:bg-elevated disabled:text-fg-subtle"
          @click="submit"
        >{{ ITEM_COMMENT_SUBMIT }}</button>
      </div>
    </div>
  </div>
</template>
