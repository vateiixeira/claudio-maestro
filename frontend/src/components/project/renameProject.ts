import { errorMessage } from '../../api/http'
import { useNoticeStore } from '../../stores/notice'
import { useProjectsStore } from '../../stores/projects'

/** Renames a project and offers to undo it. Throws what the API answers, for the form that asked to show. */
export async function renameProject(id: number, name: string): Promise<void> {
  const projects = useProjectsStore()
  const notices = useNoticeStore()
  const previous = projects.byId(id)?.name
  await projects.rename(id, name)
  if (previous === undefined || previous === name) return
  notices.show('Nome do projeto atualizado.', {
    label: 'Desfazer',
    run: async () => {
      try {
        await projects.rename(id, previous)
      } catch (e) {
        notices.show(`O nome anterior não voltou. ${errorMessage(e)}`)
      }
    },
  })
}
