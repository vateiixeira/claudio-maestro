import { defineStore } from 'pinia'
import { ref, shallowRef } from 'vue'

export interface NoticeAction {
  label: string
  run: () => unknown
}

/** A short notice for the person, shown wherever the app mounts `NoticeBar` (a page that sends them elsewhere leaves its reason here). */
export const useNoticeStore = defineStore('notice', () => {
  const message = ref<string | null>(null)
  /** Counts every `show`, so the same text shown again is a new notice (the bar restarts its timer). */
  const shownCount = ref(0)
  /** What the notice offers beside the text: "Desfazer", for what was done without asking first. */
  const action = shallowRef<NoticeAction | null>(null)

  function show(text: string, offer: NoticeAction | null = null): void {
    message.value = text
    action.value = offer
    shownCount.value++
  }

  /** Runs the offer and closes the notice, so it cannot run twice. */
  function runAction(): void {
    const run = action.value?.run
    clear()
    void run?.()
  }

  function clear(): void {
    message.value = null
    action.value = null
  }

  return { message, action, shownCount, show, runAction, clear }
})
