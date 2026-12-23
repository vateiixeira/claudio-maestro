<script setup lang="ts" generic="T extends string | number | boolean | null">
import { nextTick, ref, useId } from 'vue'

// Up to six options, all on the screen: one tap instead of opening a list. Arrows walk between them, as in any radio group.
export interface Choice<V> {
  value: V
  label: string
  /** One short line of what choosing it means. */
  hint?: string
  emoji?: string
  disabled?: boolean
}
const props = withDefaults(defineProps<{
  modelValue: T
  label: string
  options: Choice<T>[]
  /** The label is already written near it on the screen. */
  hideLabel?: boolean
  disabled?: boolean
  test?: string
}>(), { test: 'choice' })
const emit = defineEmits<{ 'update:modelValue': [value: T] }>()
const id = useId()
const root = ref<HTMLElement | null>(null)

function choose(option: Choice<T>) {
  if (props.disabled || option.disabled || option.value === props.modelValue) return
  emit('update:modelValue', option.value)
}
function move(event: KeyboardEvent, from: number) {
  const step = event.key === 'ArrowRight' || event.key === 'ArrowDown' ? 1 : event.key === 'ArrowLeft' || event.key === 'ArrowUp' ? -1 : 0
  if (!step) return
  event.preventDefault()
  for (let i = 1; i <= props.options.length; i++) {
    const index = (from + step * i + props.options.length * i) % props.options.length
    const option = props.options[index]!
    if (option.disabled) continue
    choose(option)
    void nextTick(() => root.value?.querySelectorAll<HTMLElement>('[role="radio"]')[index]?.focus())
    return
  }
}
const tabStop = (index: number) => {
  const selected = props.options.findIndex((o) => o.value === props.modelValue)
  return index === (selected < 0 ? 0 : selected) ? 0 : -1
}
</script>

<template>
  <div class="flex min-w-0 flex-col gap-1.5">
    <span :id="id" class="text-sm font-medium text-fg" :class="{ 'sr-only': hideLabel }">{{ label }}</span>
    <div ref="root" role="radiogroup" :aria-labelledby="id" class="flex flex-wrap gap-2">
      <button
        v-for="(option, index) in options"
        :key="String(option.value)"
        type="button"
        role="radio"
        :data-test="test"
        :data-value="option.value"
        :aria-checked="option.value === modelValue"
        :tabindex="tabStop(index)"
        :disabled="disabled || option.disabled"
        class="flex min-h-10 min-w-0 cursor-pointer items-center gap-2 rounded-lg border px-3 py-1.5 text-left text-sm focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary disabled:cursor-default disabled:opacity-50 pointer-coarse:min-h-11"
        :class="option.value === modelValue ? 'border-primary bg-card text-fg' : 'border-line-strong text-fg-muted hover:bg-panel hover:text-fg'"
        @click="choose(option)"
        @keydown="move($event, index)"
      >
        <span v-if="option.emoji" class="emoji shrink-0" :data-emoji="option.emoji" aria-hidden="true" />
        <span class="flex min-w-0 flex-col">
          <span class="first-letter:uppercase" :class="{ 'font-medium': option.value === modelValue }">{{ option.label }}</span>
          <span v-if="option.hint" class="text-xs text-fg-muted">{{ option.hint }}</span>
        </span>
      </button>
    </div>
  </div>
</template>
