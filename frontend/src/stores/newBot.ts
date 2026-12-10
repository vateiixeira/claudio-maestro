import { defineStore } from 'pinia'
import { ref } from 'vue'

/** Whether the "Novo bot" dialog is open. */
export const useNewBotStore = defineStore('newBot', () => {
  const isOpen = ref(false)

  function open(): void {
    isOpen.value = true
  }

  function close(): void {
    isOpen.value = false
  }

  return { isOpen, open, close }
})
