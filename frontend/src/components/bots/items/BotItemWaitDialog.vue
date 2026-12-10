<script setup lang="ts">
import { computed, nextTick, onMounted, ref, useId } from 'vue'
import { fill } from '../../../bots/texts'
import { ITEM_WAIT_CONFIRM, ITEM_WAIT_PLACEHOLDER, ITEM_WAIT_TITLE, ITEM_WAIT_TITLE_MANY } from '../../../bots/textsItems'
import ConfirmDialog from '../../ConfirmDialog.vue'

// "O que … está esperando?": Waiting says what the item waits on, one line of up to 200 characters, before it moves. Moving to any
// other status needs nothing. `initial` starts the field with what a Waiting item already waits on (waiting again edits it).
// The parent mounts it when it opens (`v-if`).
const MAX = 200

const props = defineProps<{
  /** The title of the item, for a move of one; the title of the dialog says it. */
  title?: string
  /** How many items move. */
  count: number
  initial?: string
}>()
const emit = defineEmits<{ confirm: [note: string]; cancel: [] }>()

const fieldId = useId()
const field = ref<HTMLInputElement | null>(null)
const note = ref(props.initial ?? '')
const trimmed = computed(() => note.value.trim())
const valid = computed(() => trimmed.value.length > 0 && trimmed.value.length <= MAX)
const heading = computed(() => (props.count > 1 ? fill(ITEM_WAIT_TITLE_MANY, { count: props.count }) : fill(ITEM_WAIT_TITLE, { title: props.title ?? '' })))

function confirm() {
  if (valid.value) emit('confirm', trimmed.value)
}
function onEnter(event: KeyboardEvent) {
  // Enter that closes an accent being composed is not a confirmation.
  if (event.isComposing) return
  event.preventDefault()
  confirm()
}

onMounted(async () => {
  await nextTick()
  field.value?.focus()
  field.value?.select()
})
</script>

<template>
  <ConfirmDialog :title="heading" :confirm-label="ITEM_WAIT_CONFIRM" :confirm-disabled="!valid" :autofocus="false" @confirm="confirm" @cancel="emit('cancel')">
    <input
      :id="fieldId"
      ref="field"
      v-model="note"
      type="text"
      data-test="wait-note"
      :maxlength="MAX"
      :placeholder="ITEM_WAIT_PLACEHOLDER"
      :aria-label="ITEM_WAIT_PLACEHOLDER"
      autocomplete="off"
      class="h-9 w-full rounded-lg border border-line-strong bg-card px-3 text-sm text-fg placeholder:text-fg-subtle focus-visible:outline-2 focus-visible:outline-primary"
      @keydown.enter="onEnter"
    />
  </ConfirmDialog>
</template>
