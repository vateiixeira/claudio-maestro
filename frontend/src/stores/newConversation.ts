import { defineStore } from 'pinia'
import { ref } from 'vue'
import type { AgentProvider } from '../types/api'

/**
 * Whether the "Nova conversa" modal is open, and the project and group it should start on.
 * `presetGroupId`: `undefined` = no preference (the saved draft applies), `null` = no group.
 */
export const useNewConversationStore = defineStore('newConversation', () => {
  const isOpen = ref(false)
  const presetProvider = ref<AgentProvider>()
  const presetProjectId = ref<number | null>(null)
  const presetGroupId = ref<number | null | undefined>(undefined)

  function open(projectId: number | null = null, groupId?: number | null, provider?: AgentProvider): void {
    presetProvider.value = provider
    presetProjectId.value = projectId
    presetGroupId.value = groupId
    isOpen.value = true
  }

  function close(): void {
    isOpen.value = false
  }

  return { isOpen, presetProvider, presetProjectId, presetGroupId, open, close }
})
