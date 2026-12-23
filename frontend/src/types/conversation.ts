import type { NoteCode } from '../conversation/terminalText'
import type { GitHubRunPlace, RunTrigger } from './automations'
import type { ContextUsage, DisplayState, Effort, PermissionMode, RemoteControlState, ModelSwitch, SessionState } from './api'

// Conversation items as the backend sends them (snapshot `items` and `item.upsert`).

/** Image or document the user attached, without its data. */
export interface Attachment {
  type: 'image' | 'document'
  media_type: string | null
  size: number | null
}

/** A command the user ran in the session's terminal and sent to Claude. */
export interface TerminalRun {
  command: string
  output: string
  /** Null when the command had not finished (the user typed into it, or the shell exited). */
  exit_code: number | null
  duration_ms: number | null
  /** Why the output is not the whole output of the command. */
  notes: NoteCode[]
}

export interface UserItem {
  type: 'user'
  id: string
  text: string
  images?: Attachment[]
  /** A message that came from the terminal: shown as a command box, `text` is empty. */
  terminal_run?: TerminalRun | null
  /** Pieces of terminal output attached to the message, in the order they were attached. */
  terminal_snippets?: string[]
  /** Sent live from the Claude app (Remote Control), not typed here. */
  remote?: boolean
  /**
   * Set when the Maestro wrote the message: the orchestration (mail of agents handed over as a card) or an automation run (the prompt
   * it sent). Either one is shown as a compact row, not a bubble.
   */
  origin?: MessageOrigin | AutomationRunOrigin | AutomationResultOrigin | null
  /** The notes a bot's turn carried before the words, by kind (`soul`, `memory`); the text may be empty. */
  bot_notes?: string[]
  /** The message that starts the setup of a bot (marked on every kickoff of the conversation): shown as a line, not a bubble. */
  kickoff?: boolean
  /** A message of the person that waits for the chat to be free; the item is replaced, with the same id, when it leaves. */
  pending?: boolean
  /** When the item was created (Unix seconds); absent or null when the history does not say. Same on every item type. */
  at?: number | null
}

/** One message of the mail of agents inside a card. `from` is an address (`run:<id>`, `dispatch:<id>`). */
export interface OriginMessage {
  id: string
  from: string
  type: string
  priority: string
  subject: string
  first_line: string
  /** Set when the message is a request between bots the Maestro recorded. */
  bot_request?: BotRequest | null
}

/** A bot of a request. After the bot was deleted only `name` is left (`id`, `mascot` and `color` are null). */
export interface BotRequestBot {
  id: string | null
  name: string
  mascot: string | null
  color: string | null
}

/**
 * What the card of a request between bots says. `verb` is the heading ("asked" for a question, "handed_to" for the rest,
 * "not_sent_to" for a request refused before any message). A request that did not arrive has `state` `dropped` or `failed`,
 * and `reason` says why (`paused`, or another).
 */
export interface BotRequest {
  verb: 'asked' | 'handed_to' | 'not_sent_to'
  fromBot: BotRequestBot | null
  toBot: BotRequestBot | null
  state: string | null
  reason: string | null
}

/** `pointer`: the card only points at the messages (too big for the chat), the agent reads them with `check`. */
export interface MessageOrigin {
  kind: 'orchestration'
  pointer: boolean
  messages: OriginMessage[]
}

/**
 * The message a run of an automation sent to the chat (`automations/chat_rows.py`). `messages` and `pointer` never exist here: they
 * are there only so that code reading the origin of the orchestration keeps compiling when the kind is not narrowed.
 */
export interface AutomationRunOrigin {
  kind: 'automation_run'
  runId: string
  automationId: string
  /** The name of the automation (the one it has now, or the one it had when the message went). */
  name: string
  trigger: RunTrigger
  /** When the run was due (ms); null for a run no schedule made. */
  scheduledFor: number | null
  /** When the run was sent (ms). */
  dispatchedAt: number | null
  place?: GitHubRunPlace | null
  messages?: never
  pointer?: never
}

/**
 * What a run of an automation said, told to the bot's Home Chat as a message (the result of the run, or a later turn of its
 * conversation). Its text starts with `Resultado de "<name>":`. Same facts as the prompt's origin, none of them the conversation.
 */
export interface AutomationResultOrigin extends Omit<AutomationRunOrigin, 'kind'> {
  kind: 'automation_result'
}

export interface TextItem {
  type: 'text' | 'thinking'
  id: string
  text: string
  streaming: boolean
  parent_tool_use_id: string | null
  at?: number | null
  /** The reply of a bot's turn ended in the "nothing to report" marker; `text` is what came before it (maybe nothing). */
  quiet?: boolean
}

export interface ToolResult {
  content: unknown
  is_error: boolean
  details: Record<string, unknown> | null
}

export interface ToolItem {
  type: 'tool'
  id: string
  tool_use_id: string
  name: string
  input: Record<string, unknown>
  result: ToolResult | null
  streaming: boolean
  parent_tool_use_id: string | null
  /** Old session whose transcript has no result for this call. */
  result_missing?: boolean
  /** Present on `Agent`/`Task` calls. */
  subagent?: Subagent | null
  /** Present on `Bash` calls the CLI started in the background; absent in history. */
  background?: BackgroundTask | null
  at?: number | null
}

export interface BackgroundTask {
  task_id: string
  status: SubagentStatus
  summary: string | null
}

export type SubagentStatus = 'running' | 'completed' | 'failed' | 'stopped'

export interface Subagent {
  task_id: string | null
  subagent_type: string | null
  description: string | null
  status: SubagentStatus
  last_activity: string | null
  usage: { total_tokens?: number | null; tool_uses?: number | null; duration_ms?: number | null } | null
  summary: string | null
  /** When the subagent started and when it was last active (Unix seconds); null when the history does not say. */
  started_at?: number | null
  last_activity_at?: number | null
  /** The model it runs on (an id like "claude-sonnet-5-5", or the alias the call asked for); null until known. */
  model?: string | null
}

export interface NoticeItem {
  type: 'notice'
  id: string
  level: 'info' | 'warning' | 'error'
  text: string
  at?: number | null
  /** The card of a bot's memory update; secrets are already hidden. */
  memory?: { added: string[]; removed: string[]; files: string[] } | null
  /** The note of a change on a bot's items; `text` is the written line. */
  item_note?: ItemNote | null
  /** How the screen paints a notice. A notice with no presentation stays plain text. */
  presentation?: NoticePresentation | null
  /** The note of the result of a run (`automation-result`). */
  automation_result?: AutomationResultNote | null
  /** Data of a rich notice. A connector offer also records the connection at creation. */
  automation_card?: AutomationCard | null
}

export type NoticePresentation = 'automation-saved' | 'automation-run-not-started' | 'wait-ended' | 'automation-result' | 'tidy-up' | 'bot-status' | 'connector-offer'

/** What a card remembers of the automation as it was (`automation_facts`). */
export interface AutomationFacts {
  id: string
  name: string
  dtstart: number
  rrule: string
  on: unknown[] | null
  botId: string | null
  once: { by?: number } | null
  /** Only on `automation-saved`. */
  enabled?: boolean
  nextRunAt?: number | null
  timezone?: string
}

export interface AutomationSavedCard {
  presentation: 'automation-saved'
  kind: 'created' | 'updated'
  automation: AutomationFacts
}

export interface AutomationNotStartedCard {
  presentation: 'automation-run-not-started'
  run: {
    runId: string
    automation: AutomationFacts
    trigger: RunTrigger
    instructionsLength: number
    scheduledFor?: number
    place?: GitHubRunPlace | null
  }
  error: string
  /** The exact words that were to be sent. */
  text: string
  at: number
}

export interface WaitEndedCard {
  presentation: 'wait-ended'
  ending: { kind: 'expired' | 'deadline' | 'event' | 'cancelled'; at: number }
  automation: AutomationFacts
  at: number
}

/** The line a tidy-up that changed something leaves in the Home Chat (`tidy_runner.note_tidied`). */
export interface TidyUpCard {
  presentation: 'tidy-up'
  tidyUp: { botId: string; changes: number }
}

/** A passive progress line of a bot (`bot-status`): it stays plain text. */
export interface BotStatusCard {
  presentation: 'bot-status'
}

export type AutomationCard =
  | AutomationSavedCard | AutomationNotStartedCard | WaitEndedCard | TidyUpCard | BotStatusCard
  | { presentation: 'connector-offer'; connectedAtOffer?: boolean }

/** The note a run of an automation leaves in a bot's Home Chat (`BotRunner._add_note`). */
export interface AutomationResultNote {
  automationId: string
  automationName: string
  botName: string
  runId: string
  sessionId?: string
  trigger: 'schedule' | 'event'
  outcome: 'finished' | 'couldNotFinish' | string
  /** The words of the result, in markdown. */
  result: string
  at: number
  /** The message of the person the agent read it with; absent while it has not been read. */
  readWith?: string
  /** A `/clear` of the chat left it behind, never to go. */
  cleared?: boolean
}

/** The items a note names, in the order of the line. */
export interface ItemNote {
  actor: 'bot' | 'owner' | 'other_chat' | 'agent'
  words: string
  items: { uid: string; number: number; title: string }[]
}

export type ConversationItem = UserItem | TextItem | ToolItem | NoticeItem

export interface QuestionOption {
  label: string
  description?: string | null
}

export interface Question {
  question: string
  header?: string | null
  options: QuestionOption[]
  multiSelect?: boolean
}

export interface PermissionPrompt {
  kind?: 'tool' | 'question' | 'plan'
  questions?: Question[]
  plan?: string
  prompt_id: string
  tool_name: string
  input: Record<string, unknown>
  display_name?: string | null
  description?: string | null
  title?: string | null
  tool_use_id?: string | null
  suggestions?: unknown[] | null
  can_always: boolean
}

export interface SessionInit {
  session_id: string
  model: string | null
  permission_mode: string | null
}

export interface TurnResult {
  subtype: string
  is_error: boolean
  duration_ms: number | null
  total_cost_usd: number | null
  usage?: unknown
  errors?: unknown
}

export interface SessionSnapshot {
  session_id: string
  /** `look` or `tidy` for the conversation of a routine of a bot (hidden from the lists). */
  background?: 'look' | 'tidy' | null
  project_id: number
  title: string
  cwd: string
  state: SessionState
  error: string | null
  seq: number
  items: ConversationItem[]
  prompts: PermissionPrompt[]
  init: SessionInit | null
  last_seen_at?: number | null
  last_activity_at?: number
  finished?: boolean
  display_state?: DisplayState
  unread?: boolean
  awaiting_decision?: boolean
  history_truncated?: boolean
  external_activity?: boolean
  model?: string | null
  model_resolved?: string | null
  model_switch?: ModelSwitch | null
  effort?: Effort | null
  permission_mode?: PermissionMode | null
  effort_pending?: boolean
  remote_control?: boolean
  remote_control_state?: RemoteControlState
  remote_control_url?: string | null
  remote_control_error?: string | null
  context?: ContextUsage | null
  /** Output tokens the main agent generated in the running turn; 0 when none or unknown. */
  turn_output_tokens?: number
  /** When the open turn began (Unix seconds); null/absent while no turn is open. */
  turn_started_at?: number | null
}

export type PromptDecision = 'allow_once' | 'allow_always' | 'deny' | 'answer' | 'approve' | 'reject'

export interface PromptExtra {
  answers?: Record<string, string | string[]>
  message?: string
}
