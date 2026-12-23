<script setup lang="ts">
import { computed, ref } from 'vue'
import { fill } from '../../../bots/texts'
import { formatSnoozeTime, snoozePresets } from '../../../bots/itemSnooze'
import { SNOOZE_MENU, SNOOZE_PICK, SNOOZE_UNSNOOZE, SNOOZE_UNTIL } from '../../../bots/textsItems'
import BotItemMenu, { type BotItemMenuEntry } from './BotItemMenu.vue'
import BotItemSnoozeDialog from './BotItemSnoozeDialog.vue'

// "Adiar": the quick choices (`snoozePresets`: three or four, since one that lands on the time of another is left out), "Escolher
// horário…" for the dialog and, while the item is snoozed, "Trazer de volta". The menu only says what the person chose; the write is
// `useItemActions().snooze`. The button is the caller's through the slot `trigger`; without it, an alarm clock named "Adiar".
// The item keeps its status and the bot is not told.
defineOptions({ inheritAttrs: false })

const props = defineProps<{
  /** When the item wakes (ms), or `null` when it is not snoozed. */
  snoozedUntil: number | null
}>()
const emit = defineEmits<{ snooze: [at: number]; unsnooze: [] }>()

const PICK = 'pick'
const UNSNOOZE = 'unsnooze'

// Read as the menu opens: the presets resolve against it.
const now = ref(Date.now())
const picking = ref(false)

const presets = computed(() => snoozePresets(new Date(now.value)))
const entries = computed<BotItemMenuEntry[]>(() => [
  ...presets.value.map((preset) => ({ id: preset.id, label: preset.label, hint: formatSnoozeTime(preset.at, now.value) })),
  { id: PICK, label: SNOOZE_PICK, separatorBefore: true },
  ...(props.snoozedUntil === null ? [] : [{ id: UNSNOOZE, label: SNOOZE_UNSNOOZE }]),
])
const title = computed(() => (props.snoozedUntil === null ? undefined : fill(SNOOZE_UNTIL, { when: formatSnoozeTime(props.snoozedUntil, now.value) })))

function select(id: string) {
  if (id === PICK) picking.value = true
  else if (id === UNSNOOZE) emit('unsnooze')
  else {
    const preset = presets.value.find((entry) => entry.id === id)
    if (preset) emit('snooze', preset.at)
  }
}

const menu = ref<InstanceType<typeof BotItemMenu> | null>(null)
defineExpose({
  open: () => menu.value?.open(),
  close: () => menu.value?.close(),
})
</script>

<template>
  <BotItemMenu ref="menu" v-bind="$attrs" :label="SNOOZE_MENU" :title="title" :entries="entries" @open="now = Date.now()" @select="select">
    <template v-if="$slots.trigger" #trigger><slot name="trigger" /></template>
    <template v-else #trigger-icon>
      <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
        <circle cx="12" cy="13" r="8" /><path d="M12 9v4l2 2M5 3 2 6M22 6l-3-3" />
      </svg>
    </template>
  </BotItemMenu>
  <BotItemSnoozeDialog
    v-if="picking"
    @snooze="picking = false; emit('snooze', $event)"
    @cancel="picking = false"
  />
</template>
