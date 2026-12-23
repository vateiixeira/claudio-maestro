/**
 * One emoji and one color per category, for the whole app. A screen never picks its own: it asks for the category here
 * and always writes the name beside the emoji. The colors are the type tones of the theme (see `style.css`), so they
 * follow the theme in use; none of them is the ivory of actions, the amber of "waiting for you" or the green of running.
 */
export interface Identity {
  emoji: string
  name: string
  /** A CSS color, usable in `color`, `background-color` or `color-mix`. */
  color: string
}

const COMMAND = 'var(--color-type-command)'
const FILE = 'var(--color-type-file)'
const AGENT = 'var(--color-type-agent)'
const THINK = 'var(--color-type-think)'
const mix = (a: string, b: string) => `color-mix(in oklab, ${a} 55%, ${b})`

/** Who answers in a conversation. */
export const AGENTS = {
  claude: { emoji: '🎻', name: 'Claude', color: THINK },
  codex: { emoji: '🎺', name: 'Codex', color: COMMAND },
  kimi: { emoji: '🪕', name: 'Kimi', color: FILE },
} as const satisfies Record<string, Identity>

/** What the agent does in a turn: the lines of the score. */
export const WORK = {
  think: { emoji: '💭', name: 'Raciocínio', color: THINK },
  read: { emoji: '📖', name: 'Leitura', color: FILE },
  search: { emoji: '🔎', name: 'Busca', color: mix(FILE, COMMAND) },
  edit: { emoji: '✏️', name: 'Edição', color: mix(FILE, THINK) },
  command: { emoji: '⌨️', name: 'Comando', color: COMMAND },
  web: { emoji: '🌐', name: 'Internet', color: mix(COMMAND, AGENT) },
  agent: { emoji: '👥', name: 'Ajudante', color: AGENT },
  tasks: { emoji: '☑️', name: 'Tarefas', color: mix(THINK, AGENT) },
  connector: { emoji: '🔌', name: 'Conector', color: mix(AGENT, FILE) },
  other: { emoji: '🧩', name: 'Outro passo', color: 'var(--color-fg-muted)' },
} as const satisfies Record<string, Identity>
export type WorkId = keyof typeof WORK

/** Who asked for something: a conversation, a turn, an item. */
export const ORIGINS = {
  person: { emoji: '🙋', name: 'Você', color: 'var(--color-fg)' },
  bot: { emoji: '🤖', name: 'Bot', color: AGENT },
  automation: { emoji: '⏰', name: 'Automação', color: THINK },
  agent: { emoji: '🤝', name: 'Outro agente', color: COMMAND },
} as const satisfies Record<string, Identity>

/** What the person can create, as the "Criar" menu and the search write it. */
export const CREATIONS = {
  conversation: { emoji: '💬', name: 'Nova conversa', color: THINK },
  bot: { ...ORIGINS.bot, name: 'Novo bot' },
  automation: { ...ORIGINS.automation, name: 'Nova automação' },
  project: { emoji: '📁', name: 'Novo projeto', color: FILE },
} as const satisfies Record<string, Identity>

const TOOL_WORK: Record<string, WorkId> = {
  Bash: 'command', BashOutput: 'command', KillShell: 'command', KillBash: 'command', Monitor: 'command',
  Read: 'read', NotebookRead: 'read', LS: 'read',
  Grep: 'search', Glob: 'search', ToolSearch: 'search',
  Edit: 'edit', MultiEdit: 'edit', Write: 'edit', NotebookEdit: 'edit',
  WebFetch: 'web', WebSearch: 'web',
  Agent: 'agent', Task: 'agent', SendMessage: 'agent', TaskStop: 'agent', TaskOutput: 'agent',
  TodoWrite: 'tasks', TaskCreate: 'tasks', TaskUpdate: 'tasks', TaskList: 'tasks', TaskGet: 'tasks',
}

/** The kind of work of a tool by its name; tools of an MCP server are connectors. */
export function workOf(tool: string): WorkId {
  return TOOL_WORK[tool] ?? (tool.startsWith('mcp__') ? 'connector' : 'other')
}

export function agentIdentity(provider: string | null | undefined): Identity {
  return AGENTS[(provider ?? 'claude') as keyof typeof AGENTS] ?? AGENTS.claude
}
