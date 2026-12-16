import { workRow } from '../conversation/work'
import { commandFolder, str } from '../conversation/tool'
import type { ConversationItem, ToolItem } from '../types/conversation'
import { LOOK_STEPS_SHOWN } from './routines'

export interface LookStep {
  id: string
  label: string
  state: 'running' | 'done' | 'failed'
  /** The command is one of `gh`: the row wears the GitHub mark. */
  github: boolean
}

const isTool = (item: ConversationItem): item is ToolItem => item.type === 'tool'

// The bot's own program is `maestro` in the line, not its variable.
const MAESTRO = /\$?\{?\bMAESTRO\b\}?/g

/**
 * The tools of the conversation of a look, the last `shown`, as the chat names them. The look is on while the steps are shown,
 * so a call with no answer yet is running.
 */
export function lookSteps(items: ConversationItem[], shown = LOOK_STEPS_SHOWN): LookStep[] {
  return items.filter(isTool).slice(-shown).map((item) => {
    const row = workRow(item, true)
    const command = item.name === 'Bash' ? commandFolder(str(item.input?.command)).rest.trim() : ''
    return {
      id: item.id,
      label: row.desc.replace(MAESTRO, 'maestro'),
      state: row.status === 'error' ? 'failed' : row.status === 'running' || row.status === 'waiting' ? 'running' : 'done',
      github: /^gh\s/.test(command),
    }
  })
}
