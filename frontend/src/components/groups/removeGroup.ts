import { errorMessage } from '../../api/http'
import { useGroupsStore } from '../../stores/groups'
import { useNoticeStore } from '../../stores/notice'
import { useSessionsStore } from '../../stores/sessions'
import type { SessionGroup } from '../../types/api'

/**
 * Removes a group and offers to undo it. Removing only releases the conversations, so everything can come back: the undo
 * creates the group again with the same name and puts each conversation in it, except the ones moved elsewhere meanwhile.
 * Throws what the API answers to the removal, for who asked to show.
 */
export async function removeGroup(group: SessionGroup): Promise<void> {
  const groups = useGroupsStore()
  const sessions = useSessionsStore()
  const notices = useNoticeStore()
  const members = sessions.all.filter((s) => s.group_id === group.id).map((s) => s.session_id)
  await groups.remove(group.id)
  notices.show(removedText(group.name, members.length), {
    label: 'Desfazer',
    run: async () => {
      try {
        const again = await groups.create(group.project_id, group.name)
        for (const id of members) {
          const now = sessions.find(id)?.group_id
          if (now == null || now === group.id) await sessions.setGroup(id, again.id)
        }
      } catch (e) {
        notices.show(`O agrupador ${group.name} não voltou por inteiro. ${errorMessage(e)}`)
      }
    },
  })
}

function removedText(name: string, members: number): string {
  if (!members) return `Agrupador ${name} removido.`
  return `Agrupador ${name} removido. ${members === 1 ? 'A conversa dele continua, solta.' : `As ${members} conversas dele continuam, soltas.`}`
}
