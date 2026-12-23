<script setup lang="ts">
import { computed, nextTick, onMounted, ref, useId, watch } from 'vue'

// A text field of the app: the label is always on the screen, a counter appears when there is a limit, and a text of
// several lines grows with what is written instead of scrolling inside a small box.
const props = withDefaults(defineProps<{
  modelValue: string
  label: string
  hint?: string
  error?: string | null
  placeholder?: string
  /** Shows "12 de 200" and refuses what passes. */
  max?: number
  multiline?: boolean
  /** Lines before anything is written, and the most it grows to. */
  rows?: number
  maxRows?: number
  /** Code, a command, a path. */
  mono?: boolean
  disabled?: boolean
  /** `data-test` of the field itself; the wrapper takes the attributes of the caller. */
  test?: string
}>(), { rows: 3, maxRows: 16 })
const emit = defineEmits<{ 'update:modelValue': [value: string]; enter: [] }>()

const id = useId()
const field = ref<HTMLInputElement | HTMLTextAreaElement | null>(null)
const described = computed(() => [props.error ? `${id}-error` : '', props.hint ? `${id}-hint` : ''].filter(Boolean).join(' ') || undefined)
// Close to the limit the counter stops being a whisper.
const near = computed(() => props.max !== undefined && props.modelValue.length >= props.max * 0.9)

// `field-sizing: content` does this alone where the browser has it; the others measure.
const native = typeof CSS !== 'undefined' && CSS.supports?.('field-sizing', 'content')
function grow() {
  const el = field.value
  if (!props.multiline || native || !el) return
  el.style.height = 'auto'
  el.style.height = `${el.scrollHeight + 2}px`
}
onMounted(grow)
watch(() => props.modelValue, () => nextTick(grow))

defineExpose({ focus: () => field.value?.focus() })
</script>

<template>
  <div class="flex min-w-0 flex-col gap-1.5">
    <div class="flex items-baseline gap-3">
      <label :for="id" class="text-sm font-medium text-fg">{{ label }}</label>
      <span class="grow" />
      <span v-if="max !== undefined" data-test="field-counter" class="text-xs tabular-nums" :class="near ? 'text-fg' : 'text-fg-subtle'">{{ modelValue.length }} de {{ max }}</span>
    </div>
    <component
      :is="multiline ? 'textarea' : 'input'"
      :id="id"
      ref="field"
      :data-test="test"
      :value="modelValue"
      :type="multiline ? undefined : 'text'"
      :placeholder="placeholder"
      :maxlength="max"
      :disabled="disabled"
      :aria-invalid="error ? 'true' : undefined"
      :aria-describedby="described"
      class="field"
      :class="[multiline ? 'field-grow resize-y' : 'h-10', mono ? 'font-mono text-[0.8125rem]' : 'text-sm', error ? 'border-diff-del-fg' : '']"
      :style="multiline ? { '--rows': rows, '--max-rows': maxRows } : undefined"
      @input="emit('update:modelValue', ($event.target as HTMLInputElement).value)"
      @keydown.enter="multiline || emit('enter')"
    />
    <p v-if="error" :id="`${id}-error`" role="alert" class="m-0 text-[0.8125rem] text-diff-del-fg">{{ error }}</p>
    <p v-if="hint || $slots.hint" :id="`${id}-hint`" class="m-0 text-[0.8125rem] text-fg-muted"><slot name="hint">{{ hint }}</slot></p>
    <slot />
  </div>
</template>
