<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, useId } from 'vue'
import { BTN, BTN_DANGER, BTN_PRIMARY } from './ui/buttonStyles'

// A direct question in the title, what happens next in one sentence, and a button with the verb of what it does.
const props = withDefaults(
  defineProps<{ title: string; confirmLabel: string; /** The way back; name it when "Cancelar" could be read as the action. */ cancelLabel?: string; tone?: 'danger' | 'warn' | 'primary'; confirmDisabled?: boolean; autofocus?: boolean }>(),
  { cancelLabel: 'Cancelar', tone: 'primary', confirmDisabled: false, autofocus: true },
)
const emit = defineEmits<{ confirm: []; cancel: [] }>()

const titleId = useId()
const panel = ref<HTMLElement | null>(null)
const cancelButton = ref<HTMLButtonElement | null>(null)
let previous: HTMLElement | null = null

onMounted(async () => {
  previous = document.activeElement instanceof HTMLElement ? document.activeElement : null
  // On the document, not on the panel: a click on the text sends focus to the body, and Esc and Tab must still work.
  document.addEventListener('keydown', onKeydown)
  await nextTick()
  if (props.autofocus) cancelButton.value?.focus()
})
onBeforeUnmount(() => {
  document.removeEventListener('keydown', onKeydown)
  previous?.focus()
})

// Ivory moves the task forward, red destroys: the filled one is the one that is wanted.
const confirmClass = computed(() => (props.tone === 'primary' ? BTN_PRIMARY : props.tone === 'warn' ? BTN_DANGER.replace('bg-transparent', 'bg-diff-del-bg') : BTN_DANGER))

// Keeps Tab inside the dialog.
function onKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape') {
    event.preventDefault()
    emit('cancel')
    return
  }
  if (event.key !== 'Tab' || !panel.value) return
  const items = [...panel.value.querySelectorAll<HTMLElement>('button:not([disabled]), input, textarea, [tabindex]:not([tabindex="-1"])')]
  if (items.length === 0) return
  const first = items[0]
  const last = items[items.length - 1]
  if (!panel.value.contains(document.activeElement)) {
    event.preventDefault()
    ;(event.shiftKey ? last : first).focus()
  } else if (event.shiftKey && document.activeElement === first) {
    event.preventDefault()
    last.focus()
  } else if (!event.shiftKey && document.activeElement === last) {
    event.preventDefault()
    first.focus()
  }
}
</script>

<template>
  <div class="dialog-overlay" @mousedown.self.prevent>
    <section
      ref="panel"
      role="dialog"
      aria-modal="true"
      :aria-labelledby="titleId"
      class="dialog-panel flex w-full max-w-[480px] flex-col gap-4 p-5"
      :class="tone === 'warn' ? 'border-diff-del-fg/50' : 'border-line-strong'"
    >
      <h2 :id="titleId" class="m-0 text-lg leading-snug font-semibold tracking-[-0.015em] break-words">{{ title }}</h2>
      <slot />
      <div class="dialog-actions flex justify-end gap-2">
        <button ref="cancelButton" type="button" data-test="confirm-cancel" :class="BTN" @click="emit('cancel')">{{ cancelLabel }}</button>
        <button type="button" data-test="confirm-ok" :disabled="confirmDisabled" :class="confirmClass" @click="emit('confirm')">{{ confirmLabel }}</button>
      </div>
    </section>
  </div>
</template>
