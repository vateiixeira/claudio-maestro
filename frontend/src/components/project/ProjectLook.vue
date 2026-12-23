<script setup lang="ts">
import { computed } from 'vue'
import { BTN_QUIET } from '../ui/buttonStyles'
import { PROJECT_EMOJIS } from '../../projectIdentity'
import { PROJECT_COLORS } from './projectColors'

// The emoji and the color of a project, all the options on the screen: the same choice when the project is created and later.
const props = defineProps<{
  emoji: string
  color: string
  /** Offers to go back to the emoji the app suggests from the name. */
  resettable?: boolean
  disabled?: boolean
}>()
const emit = defineEmits<{ emoji: [value: string]; color: [value: string]; reset: [] }>()

const same = (a: string, b: string) => a.toLowerCase() === b.toLowerCase()
// A color set outside this list (by the API) is still the one in use: it shows, so the choice is never empty.
const colors = computed(() => PROJECT_COLORS.some((c) => same(c.value, props.color))
  ? PROJECT_COLORS
  : [{ value: props.color, label: 'Cor atual' }, ...PROJECT_COLORS])
const OPTION = 'grid size-10 cursor-pointer place-items-center rounded-lg border p-0 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary disabled:cursor-default disabled:opacity-50 pointer-coarse:size-11'
const picked = (on: boolean) => on ? 'border-primary bg-card' : 'border-transparent bg-transparent hover:border-line-strong hover:bg-card'
</script>

<template>
  <div class="flex flex-col gap-5">
    <fieldset class="m-0 min-w-0 border-0 p-0">
      <legend class="mb-2 p-0 text-sm font-medium text-fg">Cor</legend>
      <div class="flex flex-wrap gap-1.5">
        <button
          v-for="option in colors"
          :key="option.value"
          type="button"
          data-test="look-color"
          :data-value="option.value"
          :aria-label="option.label"
          :title="option.label"
          :aria-pressed="same(option.value, color)"
          :disabled="disabled"
          :class="[OPTION, picked(same(option.value, color))]"
          @click="emit('color', option.value)"
        >
          <span class="size-6 rounded-md" :style="{ backgroundColor: option.value }" />
        </button>
      </div>
    </fieldset>
    <fieldset class="m-0 min-w-0 border-0 p-0">
      <legend class="mb-2 p-0 text-sm font-medium text-fg">Emoji</legend>
      <div class="flex flex-wrap gap-1">
        <button
          v-for="option in PROJECT_EMOJIS"
          :key="option"
          type="button"
          data-test="look-emoji"
          :data-value="option"
          :aria-label="option"
          :aria-pressed="option === emoji"
          :disabled="disabled"
          :class="[OPTION, picked(option === emoji)]"
          @click="emit('emoji', option)"
        >
          <span class="emoji text-xl" :data-emoji="option" aria-hidden="true" />
        </button>
      </div>
      <button v-if="resettable" type="button" data-test="look-reset" :class="[BTN_QUIET, 'mt-2 -ml-2.5']" :disabled="disabled" @click="emit('reset')">Voltar ao emoji sugerido</button>
    </fieldset>
  </div>
</template>
