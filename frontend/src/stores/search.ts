import { defineStore } from 'pinia'
import { ref } from 'vue'

/** Whether the general search (Ctrl K) is open. */
export const useSearchStore = defineStore('search', () => {
  const isOpen = ref(false)
  function open(): void { isOpen.value = true }
  function close(): void { isOpen.value = false }
  return { isOpen, open, close }
})
