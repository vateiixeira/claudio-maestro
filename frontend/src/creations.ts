import { computed } from 'vue'
import { useRouter } from 'vue-router'
import { automationsRoute } from './automations/routes'
import { useCurrentPlace } from './currentPlace'
import { CREATIONS, type Identity } from './identity'
import { useBotsStore } from './stores/bots'
import { useNewBotStore } from './stores/newBot'
import { useNewConversationStore } from './stores/newConversation'

export interface Creation extends Identity {
  id: 'conversation' | 'bot' | 'automation' | 'project'
  hint: string
  /** The key that does the same from anywhere. */
  shortcut?: string
  run: (from?: HTMLElement | null) => void
}

/** Everything "Criar" offers, in one place: the menu of the header, the "Mais" sheet and the search share it. */
export function useCreations() {
  const router = useRouter()
  const place = useCurrentPlace()
  const bots = useBotsStore()
  const newBot = useNewBotStore()
  const newConversation = useNewConversationStore()
  return computed<Creation[]>(() => {
    const list: Creation[] = [
      { ...CREATIONS.conversation, id: 'conversation', hint: 'Pedir algo a um agente', shortcut: 'C', run: () => newConversation.open(place.projectId(), place.groupId()) },
    ]
    if (bots.loaded && bots.settings.enabled) {
      list.push({ ...CREATIONS.bot, id: 'bot', hint: 'Um agente que cuida de um assunto', run: (from = null) => newBot.open(from) })
    }
    list.push(
      { ...CREATIONS.automation, id: 'automation', hint: 'Um pedido que se repete na hora certa', run: () => { void router.push({ ...(automationsRoute() as object), query: { nova: '1' } }) } },
      { ...CREATIONS.project, id: 'project', hint: 'Uma pasta desta máquina', run: () => { void router.push('/projects/new') } },
    )
    return list
  })
}
