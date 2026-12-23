<script setup lang="ts">
import { computed, ref } from 'vue'
import { formatSnoozeTime, snoozePresets } from '../../../bots/itemSnooze'
import { fill } from '../../../bots/texts'
import { SNOOZE_MENU, SNOOZE_PICK, SNOOZE_UNSNOOZE, SNOOZE_UNTIL } from '../../../bots/textsItems'
import { BTN_QUIET, LINK } from '../../ui/buttonStyles'
import BotItemSnoozeDialog from './BotItemSnoozeDialog.vue'

// "Adiar" in the page of the item: the common times one click away, "Escolher horário…" for any other and, while the item is
// snoozed, until when and "Trazer de volta". Rows and selections use the same times in a menu (`BotItemSnoozeMenu`).
const props = defineProps<{ snoozedUntil: number | null }>()
const emit = defineEmits<{ snooze: [at: number | null] }>()

// Counted again whenever the snooze changes, and as a choice is made: a page that stays open keeps offering times ahead.
const now = ref(Date.now())
const presets = computed(() => {
  void props.snoozedUntil
  return snoozePresets(new Date(now.value))
})
const picking = ref(false)

function choose(id: string) {
  now.value = Date.now()
  const preset = presets.value.find((entry) => entry.id === id)
  if (preset) emit('snooze', preset.at)
}

const CHOICE = 'inline-flex h-9 cursor-pointer items-center rounded-lg border border-line-strong bg-transparent px-3 text-[0.8125rem] text-fg hover:bg-card focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary pointer-coarse:h-11'
</script>

<template>
  <div role="group" :aria-label="SNOOZE_MENU" class="flex flex-wrap items-center gap-2">
    <template v-if="snoozedUntil !== null">
      <span data-test="item-snoozed" class="text-sm text-fg">{{ fill(SNOOZE_UNTIL, { when: formatSnoozeTime(snoozedUntil, Date.now()) }) }}</span>
      <button type="button" data-test="item-unsnooze" :class="[LINK, 'cursor-pointer border-0 bg-transparent p-1 pointer-coarse:min-h-11']" @click="emit('snooze', null)">{{ SNOOZE_UNSNOOZE }}</button>
    </template>
    <template v-else>
      <span class="mr-1 text-sm text-fg-muted" aria-hidden="true">{{ SNOOZE_MENU }}</span>
      <button v-for="preset in presets" :key="preset.id" type="button" data-test="snooze-choice" :data-id="preset.id" :title="formatSnoozeTime(preset.at, now)" :class="CHOICE" @click="choose(preset.id)">{{ preset.label }}</button>
    </template>
    <button type="button" data-test="item-snooze" :class="BTN_QUIET" @click="picking = true">{{ SNOOZE_PICK }}</button>
    <BotItemSnoozeDialog v-if="picking" @snooze="picking = false; emit('snooze', $event)" @cancel="picking = false" />
  </div>
</template>
