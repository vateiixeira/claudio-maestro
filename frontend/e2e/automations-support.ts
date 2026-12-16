import { execFileSync } from 'node:child_process'
import type { Page } from '@playwright/test'
import { expect } from './fixtures'
import { headers, type Bot } from './bots-items-support'
import { e2eDatabase } from './e2e-database'

// Apoio dos specs das automações (`automations-*.e2e.ts`): criar automações de bot pela API e ligar um item a uma delas.

export interface AutomationInfo { id: string; name: string }

interface Options {
  prompt?: string
  enabled?: boolean
  runsIn?: 'new' | 'chat'
  // Uma espera: roda uma vez, quando acontecer, ou até este instante.
  waitBy?: number
}

const DAY = 24 * 60 * 60 * 1000

/** Cria pela API (`POST /api/automations`) uma automação do bot: diária às 18:30, ou uma espera quando `waitBy` vem. */
export async function createAutomation(
  page: Page, baseURL: string | undefined, bot: Bot, name: string, options: Options = {},
): Promise<AutomationInfo> {
  const base = { name, prompt: options.prompt ?? `Prompt de ${name}`, bot: { botId: bot.id, runsIn: options.runsIn ?? 'new' } }
  const body = options.waitBy !== undefined
    ? { ...base, once: { by: options.waitBy }, on: [] }
    : { ...base, rrule: 'FREQ=DAILY;BYHOUR=18;BYMINUTE=30', dtstart: Date.now(), timezone: 'America/Sao_Paulo', enabled: options.enabled ?? true }
  const response = await page.request.post('/api/automations', { headers: headers(baseURL), data: body })
  expect(response.status(), await response.text()).toBe(201)
  const { automation } = (await response.json()) as { automation: AutomationInfo }
  return automation
}

export const tomorrow = () => Date.now() + DAY

export async function setEnabled(page: Page, baseURL: string | undefined, id: string, enabled: boolean) {
  const response = await page.request.patch(`/api/automations/${id}`, { headers: headers(baseURL), data: { enabled } })
  expect(response.ok(), await response.text()).toBeTruthy()
}

/**
 * Liga o item à automação (`automation:<id>`). Não há rota HTTP nem semente do E2E que faça isso (o `maestro automations
 * create --item` só roda dentro de uma sessão do bot), então a linha vai direto para a tabela `bot_item_links` do banco
 * descartável, que fica em `<data>/maestro.db` (a pasta do bot é `<data>/bots/<pasta>`). `e2eDatabase` recusa um banco que não seja
 * o do servidor do E2E.
 */
export function linkItemToAutomation(bot: Bot & { home: string }, itemUid: string, automationId: string) {
  const db = e2eDatabase(bot.home)
  const script = [
    'import sqlite3, sys',
    'db, uid, ref = sys.argv[1:4]',
    'conn = sqlite3.connect(db, timeout=10)',
    'event = conn.execute("SELECT MIN(id) FROM bot_item_events WHERE item_uid = ?", (uid,)).fetchone()[0]',
    'conn.execute("INSERT INTO bot_item_links (item_uid, kind, ref, added_event) VALUES (?, \'automation\', ?, ?)", (uid, ref, event))',
    'conn.commit()',
  ].join('\n')
  execFileSync('python3', ['-I', '-c', script, db, itemUid, automationId])
}

/** Semeia uma linha de automação no chat (`POST /api/e2e/automation-chat`): vem de novo ao recarregar a conversa. */
export async function seedAutomationChat(
  page: Page, baseURL: string | undefined, line: { sessionId: string; id: string; payload: object; text: string; kind?: 'card' | 'note' },
) {
  const response = await page.request.post('/api/e2e/automation-chat', { headers: headers(baseURL), data: { kind: 'card', ...line } })
  expect(response.status(), await response.text()).toBe(200)
}

/**
 * O que o "Enviar de novo" lê: a linha de `automation_not_started` (o cartão de um run que não começou). Só o motor a grava,
 * e nenhuma rota do E2E faz isso, então ela vai direto para o banco descartável, como em `linkItemToAutomation`.
 */
export function saveNotStarted(
  bot: Bot & { home: string },
  row: { runId: string; automationId: string; name: string; text: string; error: string; at: number },
) {
  const db = e2eDatabase(bot.home)
  const script = [
    'import sqlite3, sys',
    'db, run, automation, name, bot, text, error, at = sys.argv[1:9]',
    'conn = sqlite3.connect(db, timeout=10)',
    'conn.execute("INSERT INTO automation_not_started (run_id, automation_id, automation_name, bot_id, session_id, text, error, at)'
      + ' VALUES (?, ?, ?, ?, NULL, ?, ?, ?)", (run, automation, name, bot, text, error, int(at)))',
    'conn.commit()',
  ].join('\n')
  execFileSync('python3', ['-I', '-c', script, db, row.runId, row.automationId, row.name, bot.id, row.text, row.error, String(row.at)])
}
