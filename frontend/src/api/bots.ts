import type {
  Bot, BotChat, BotCreate, BotMemory, BotMemoryChange, BotOverview, BotRoundPrompts, BotSkill, BotSoul, BotsSettings, BotUpdate,
} from '../types/api'
import type { BotGitHubState } from '../types/api'
import { request } from './http'

const base = '/api/bots'
const at = (botId: string) => `${base}/${encodeURIComponent(botId)}`

// Every refusal of the bots is `detail: {code, message}`: the screen shows the message and decides by `ApiError.data.code`.

export function listBots(): Promise<Bot[]> {
  return request('GET', base)
}

export function createBot(input: BotCreate = {}): Promise<Bot> {
  return request('POST', base, input)
}

export function getBotGitHub(botId: string, refresh = false): Promise<BotGitHubState> {
  return request('GET', `${at(botId)}/github${refresh ? '?refresh=true' : ''}`)
}

export function getBot(botId: string): Promise<Bot> {
  return request('GET', at(botId))
}

export function updateBot(botId: string, changes: BotUpdate): Promise<Bot> {
  return request('PATCH', at(botId), changes)
}

export function pauseBot(botId: string): Promise<Bot> {
  return request('POST', `${at(botId)}/pause`)
}

export function resumeBot(botId: string): Promise<Bot> {
  return request('POST', `${at(botId)}/resume`)
}

/** Forgets the bot and its conversations in the Maestro; the folder stays. */
export function deleteBot(botId: string): Promise<void> {
  return request('DELETE', at(botId))
}

export function listBotChats(botId: string, includeClosed = false): Promise<BotChat[]> {
  return request('GET', `${at(botId)}/chats${includeClosed ? '?include_closed=true' : ''}`)
}

/** The permission requests the rounds of the bot wait on (the newest round first). */
export function getRoundPrompts(botId: string): Promise<BotRoundPrompts[]> {
  return request('GET', `${at(botId)}/round-prompts`)
}

/** A new side chat; `id` has the `chat:` prefix, `session_id` is the plain id. */
export function createBotChat(
  botId: string,
  input: { title?: string; first_message?: string } = {},
): Promise<{ id: string; session_id: string }> {
  return request('POST', `${at(botId)}/chats`, input)
}

/** "Novo Home Chat": the earlier one stays as a closed chat. */
export function newHomeChat(botId: string): Promise<{ id: string; session_id: string }> {
  return request('POST', `${at(botId)}/home-chat`)
}

/** "Marcar como não lido": the Home Chat reads as unread again. */
export function markBotUnread(botId: string): Promise<{ id: string; session_id: string; unread: boolean }> {
  return request('POST', `${at(botId)}/unread`)
}

export function getBotsSettings(): Promise<BotsSettings> {
  return request('GET', `${base}/settings`)
}

/** Changes the switches named; the answer has both as saved. */
export function putBotsSettings(changes: Partial<BotsSettings>): Promise<BotsSettings> {
  return request('PUT', `${base}/settings`, changes)
}

export function getBotsOverview(): Promise<BotOverview[]> {
  return request('GET', `${base}/overview`)
}

// --- Soul, memory and skills ---------------------------------------------------------------------------

export function getSoul(botId: string): Promise<BotSoul> {
  return request('GET', `${at(botId)}/soul`)
}

/** Saves the soul if the file still has `baseVersion`; else 409 `soul_conflict`, with `detail.disk` (what the file holds now). */
export function putSoul(botId: string, text: string, baseVersion: string): Promise<BotSoul> {
  return request('PUT', `${at(botId)}/soul`, { text, base_version: baseVersion })
}

export function getMemory(botId: string): Promise<BotMemory> {
  return request('GET', `${at(botId)}/memory`)
}

export function rememberFact(botId: string, text: string): Promise<BotMemory> {
  return request('POST', `${at(botId)}/memory/facts`, { text })
}

/** Rewrites the fact `line` (as the screen read it) as `text`; 409 `memory_fact_gone` when it is not there any more. */
export function editFact(botId: string, line: string, text: string): Promise<BotMemory> {
  return request('PATCH', `${at(botId)}/memory/facts`, { line, text })
}

export function forgetFact(botId: string, line: string): Promise<BotMemory> {
  return request('POST', `${at(botId)}/memory/forget`, { line })
}

export function getMemoryHistory(botId: string): Promise<BotMemoryChange[]> {
  return request('GET', `${at(botId)}/memory/history`)
}

/** Undoes one change; 409 `bot_memory_undo_stale` when its lines changed since. */
export function undoMemory(botId: string, entryId: number): Promise<BotMemory> {
  return request('POST', `${at(botId)}/memory/history/${entryId}/undo`)
}

export function listSkills(botId: string): Promise<BotSkill[]> {
  return request('GET', `${at(botId)}/skills`)
}
