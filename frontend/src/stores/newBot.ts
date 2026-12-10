import { defineStore } from 'pinia'
import { ref } from 'vue'

/** Whether the "Novo bot" dialog is open, and the element that asked for it. */
export const useNewBotStore = defineStore('newBot', () => {
  const isOpen = ref(false)
  // Where the focus goes back when the dialog closes: the button that asked for it, which can be gone by then
  // (a menu item that closes on click). `null` leaves it to the dialog, which falls back to the element that had the focus.
  const opener = ref<HTMLElement | null>(null)

  function open(from: HTMLElement | null = null): void {
    opener.value = from
    isOpen.value = true
  }

  function close(): void {
    isOpen.value = false
    opener.value = null
  }

  return { isOpen, opener, open, close }
})
