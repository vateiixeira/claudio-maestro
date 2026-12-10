<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref, useId } from 'vue'
import { fill } from '../../bots/texts'
import { SOUL_FILE_CHANGED_ON_DISK, SOUL_KEEP_MINE, SOUL_LEAVE_DESCRIPTION, SOUL_USE_THEIRS } from '../../bots/textsSoul'

// What to do with an edit of the soul that is waiting for a choice (the file changed on the disk) before leaving the settings.
// Dismissing (Esc) stays, as in the Orca. The focus starts on "Usar a do disco", which writes nothing over the disk.
defineProps<{ file: string }>()
const emit = defineEmits<{ mine: []; theirs: []; stay: [] }>()

const titleId = useId()
const panel = ref<HTMLElement | null>(null)
const theirsButton = ref<HTMLButtonElement | null>(null)
let previous: HTMLElement | null = null

function onKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape') {
    event.preventDefault()
    emit('stay')
    return
  }
  if (event.key !== 'Tab' || !panel.value) return
  const items = [...panel.value.querySelectorAll<HTMLElement>('button:not([disabled])')]
  const first = items[0]
  const last = items[items.length - 1]
  if (!first || !last) return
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

onMounted(async () => {
  previous = document.activeElement instanceof HTMLElement ? document.activeElement : null
  document.addEventListener('keydown', onKeydown)
  await nextTick()
  theirsButton.value?.focus()
})
onBeforeUnmount(() => {
  document.removeEventListener('keydown', onKeydown)
  if (previous?.isConnected) previous.focus()
})
</script>

<template>
  <div class="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4" @mousedown.self.prevent>
    <section
      ref="panel"
      data-test="soul-leave-dialog"
      role="alertdialog"
      aria-modal="true"
      :aria-labelledby="titleId"
      class="flex w-full max-w-[480px] flex-col gap-3.5 rounded-2xl border border-line-strong bg-panel p-5 shadow-2xl"
    >
      <h2 :id="titleId" class="m-0 text-[1.0625rem] font-semibold tracking-[-0.015em] break-words">{{ fill(SOUL_FILE_CHANGED_ON_DISK, { file }) }}</h2>
      <p class="m-0 text-sm text-fg-muted">{{ SOUL_LEAVE_DESCRIPTION }}</p>
      <div class="flex flex-wrap justify-end gap-2">
        <button
          ref="theirsButton"
          type="button"
          data-test="soul-leave-theirs"
          class="h-9 cursor-pointer rounded-lg border border-line-strong bg-transparent px-3.5 text-sm font-medium text-fg hover:bg-card focus-visible:outline-2 focus-visible:outline-primary"
          @click="emit('theirs')"
        >{{ SOUL_USE_THEIRS }}</button>
        <button
          type="button"
          data-test="soul-leave-mine"
          class="h-9 cursor-pointer rounded-lg border-0 bg-primary px-3.5 text-sm font-semibold text-primary-fg hover:bg-primary-soft focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
          @click="emit('mine')"
        >{{ SOUL_KEEP_MINE }}</button>
      </div>
    </section>
  </div>
</template>
