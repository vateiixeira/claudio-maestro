<script setup lang="ts">
import { computed, ref } from 'vue'
import { COLORS, PICKABLE_MASCOTS, colorName, mascotUrl } from '../../bots/mascots'
import { NEW_COLOR, NEW_PICTURE, NEW_PICTURE_MASCOT, fill } from '../../bots/texts'

// The picture of a bot: a grid of the mascots one can pick and the 11 background colors, each one a button with `aria-pressed`.
// Only the current option is in the Tab order; the arrows move the focus and Enter (or Space) picks what has it.
const props = defineProps<{ mascot: string; color: string }>()
const emit = defineEmits<{ update: [value: { mascot: string; color: string }] }>()

const MASCOT_COLUMNS = 5
const COLOR_COLUMNS = 6

const mascotRefs = ref<HTMLButtonElement[]>([])
const colorRefs = ref<HTMLButtonElement[]>([])

// A bot that kept a retired mascot has none of the options current; the first one then takes the Tab.
const mascotStop = computed(() => Math.max(0, PICKABLE_MASCOTS.indexOf(props.mascot)))
const colorStop = computed(() => Math.max(0, COLORS.indexOf(props.color.toLowerCase())))

// The check on the picked color is white over a dark one and black over a light one.
function onDark(hex: string): boolean {
  const n = Number.parseInt(hex.slice(1), 16)
  return 0.299 * ((n >> 16) & 255) + 0.587 * ((n >> 8) & 255) + 0.114 * (n & 255) < 140
}

function pick(mascot: string, color: string) {
  emit('update', { mascot, color })
}

function target(key: string, index: number, count: number, columns: number): number | null {
  if (key === 'ArrowRight') return Math.min(count - 1, index + 1)
  if (key === 'ArrowLeft') return Math.max(0, index - 1)
  if (key === 'ArrowDown') return index + columns < count ? index + columns : index
  if (key === 'ArrowUp') return index - columns >= 0 ? index - columns : index
  if (key === 'Home') return 0
  if (key === 'End') return count - 1
  return null
}

function onKey(event: KeyboardEvent, index: number, refs: HTMLButtonElement[], count: number, columns: number, choose: () => void) {
  if (event.key === 'Enter' || event.key === ' ') {
    event.preventDefault()
    choose()
    return
  }
  const next = target(event.key, index, count, columns)
  if (next === null) return
  event.preventDefault()
  refs[next]?.focus()
}
</script>

<template>
  <div class="flex min-w-0 flex-col gap-4">
    <div class="flex flex-col gap-1.5">
      <span aria-hidden="true" class="text-sm font-medium text-fg">{{ NEW_PICTURE }}</span>
      <div role="group" :aria-label="NEW_PICTURE" class="grid w-fit grid-cols-5 gap-1.5">
        <button
          v-for="(id, index) in PICKABLE_MASCOTS"
          :key="id"
          :ref="(el) => { if (el) mascotRefs[index] = el as HTMLButtonElement }"
          type="button"
          data-test="mascot-option"
          :aria-label="fill(NEW_PICTURE_MASCOT, { n: index + 1, total: PICKABLE_MASCOTS.length })"
          :aria-pressed="id === mascot"
          :tabindex="index === mascotStop ? 0 : -1"
          class="flex h-11 w-11 cursor-pointer items-center justify-center rounded-lg border-2 bg-card p-0.5 hover:bg-elevated focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
          :class="id === mascot ? 'border-primary' : 'border-transparent'"
          @click="pick(id, color)"
          @keydown="onKey($event, index, mascotRefs, PICKABLE_MASCOTS.length, MASCOT_COLUMNS, () => pick(id, color))"
        >
          <span class="flex h-full w-full items-center justify-center overflow-hidden rounded-md" :style="{ backgroundColor: color }">
            <img :src="mascotUrl(id)" alt="" draggable="false" class="h-full w-full object-contain" />
          </span>
        </button>
      </div>
    </div>
    <div class="flex flex-col gap-1.5">
      <span aria-hidden="true" class="text-sm font-medium text-fg">{{ NEW_COLOR }}</span>
      <div role="group" :aria-label="NEW_COLOR" class="grid w-fit grid-cols-6 gap-1.5">
        <button
          v-for="(hex, index) in COLORS"
          :key="hex"
          :ref="(el) => { if (el) colorRefs[index] = el as HTMLButtonElement }"
          type="button"
          data-test="color-option"
          :aria-label="colorName(hex)"
          :title="colorName(hex)"
          :aria-pressed="hex === color.toLowerCase()"
          :tabindex="index === colorStop ? 0 : -1"
          class="flex h-9 w-9 cursor-pointer pointer-coarse:h-11 pointer-coarse:w-11 items-center justify-center rounded-lg border-2 p-0 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
          :class="hex === color.toLowerCase() ? 'border-primary' : 'border-line-strong'"
          :style="{ backgroundColor: hex }"
          @click="pick(mascot, hex)"
          @keydown="onKey($event, index, colorRefs, COLORS.length, COLOR_COLUMNS, () => pick(mascot, hex))"
        >
          <svg v-if="hex === color.toLowerCase()" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" :class="onDark(hex) ? 'stroke-white' : 'stroke-black'" aria-hidden="true"><path d="M5 12.5 10 17 19 7" /></svg>
        </button>
      </div>
    </div>
  </div>
</template>
