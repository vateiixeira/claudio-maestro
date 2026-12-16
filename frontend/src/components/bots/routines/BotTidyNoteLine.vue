<script setup lang="ts">
import { computed, ref } from 'vue'
import { fill } from '../../../bots/texts'
import {
  TIDY_NOTE_CHANGES, TIDY_NOTE_CHANGES_ONE, TIDY_NOTE_LEAD, TIDY_NOTE_REVIEW, TIDY_NOTE_REVIEW_ONE,
} from '../../../bots/textsTidyNote'
import type { NoticeItem } from '../../../types/conversation'
import BotTidyReview from './BotTidyReview.vue'

// "Memória arrumada · 3 mudanças": the quiet line a tidy-up that changed something leaves in the Home Chat. The count is a button
// that opens the review of that tidy-up (with the way to the History of the memory). A note without the data of the card (an
// older one) paints the text the backend wrote.
const props = defineProps<{ item: NoticeItem }>()

const tidy = computed(() => (props.item.automation_card?.presentation === 'tidy-up' ? props.item.automation_card.tidyUp : null))
const changes = computed(() => tidy.value?.changes ?? 0)
const one = computed(() => changes.value === 1)
const reviewing = ref(false)
</script>

<template>
  <p data-test="tidy-note" class="m-0 py-[3px] text-[0.84375rem] leading-[1.6] [overflow-wrap:anywhere]">
    <template v-if="tidy">
      <span data-test="tidy-note-lead" class="text-fg-muted">{{ TIDY_NOTE_LEAD }}</span>
      <span class="text-fg-muted"> · </span>
      <button
        type="button"
        data-test="tidy-note-review"
        :aria-label="one ? TIDY_NOTE_REVIEW_ONE : fill(TIDY_NOTE_REVIEW, { count: changes })"
        class="cursor-pointer border-0 bg-transparent p-0 text-[inherit] text-info-soft underline decoration-dotted underline-offset-2 hover:decoration-solid focus-visible:outline-2 focus-visible:outline-primary"
        @click="reviewing = true"
      >{{ one ? TIDY_NOTE_CHANGES_ONE : fill(TIDY_NOTE_CHANGES, { count: changes }) }}</button>
      <BotTidyReview v-if="reviewing" :bot-id="tidy.botId" :from-chat="true" @close="reviewing = false" />
    </template>
    <span v-else class="text-fg-muted">{{ item.text }}</span>
  </p>
</template>
