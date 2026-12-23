import { useRoute } from 'vue-router'
import { useSessionsStore } from './stores/sessions'

/** The project and the group on screen, so what the person creates starts next to what they are looking at. */
export function useCurrentPlace() {
  const route = useRoute()
  const sessions = useSessionsStore()
  function projectId(): number | null {
    if (route.name === 'project') return Number(route.params.id)
    if (route.name === 'session') return sessions.find(String(route.params.id))?.project_id ?? null
    return null
  }
  /** `null` = the open conversation has no group; `undefined` = no conversation open, so no preference. */
  function groupId(): number | null | undefined {
    if (route.name !== 'session') return undefined
    const session = sessions.find(String(route.params.id))
    return session ? (session.group_id ?? null) : undefined
  }
  return { projectId, groupId }
}
