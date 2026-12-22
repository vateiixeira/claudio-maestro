import type { MenuOption } from '../components/session/OptionMenu.vue'
import type { Project } from '../types/api'
import { NEW_PROJECT_NONE } from './textsNew'

/** The value of "no project" in the menu, which works with text only: a project goes as its id in text. */
export const NO_PROJECT = 'none'

/** The choices of the project of a bot: none (a generic bot) and the projects given, each with its folder. */
export function projectMenuOptions(projects: readonly Project[]): MenuOption[] {
  return [
    { value: NO_PROJECT, label: NEW_PROJECT_NONE },
    ...projects.map((project) => ({ value: String(project.id), label: project.name, description: project.path })),
  ]
}
