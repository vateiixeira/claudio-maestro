import { defineStore } from 'pinia'
import { ref } from 'vue'

/** A short notice for the person, shown wherever the app mounts `NoticeBar` (a page that sends them elsewhere leaves its reason here). */
export const useNoticeStore = defineStore('notice', () => {
  const message = ref<string | null>(null)
  /** Counts every `show`, so the same text shown again is a new notice (the bar restarts its timer). */
  const shownCount = ref(0)

  function show(text: string): void {
    message.value = text
    shownCount.value++
  }

  function clear(): void {
    message.value = null
  }

  return { message, shownCount, show, clear }
})
