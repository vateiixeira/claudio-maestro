import type { Page } from '@playwright/test'
import { expect } from './fixtures'

// Apoio dos specs dos itens dos bots (`bots-items*.e2e.ts`): criar o bot, semear itens pela rota de teste e apagar o bot.

export interface Bot { id: string; name: string; chat_session_id: string }
export interface Seeded { uid: string; number: number }
export interface Seed {
  title: string
  status?: 'planned' | 'in_progress' | 'waiting' | 'needs_you'
  description?: string
  done_means?: string
  wait?: string
  question?: { text: string; ask?: unknown; asks?: unknown[] }
}

export function headers(baseURL: string | undefined) {
  return { 'X-Maestro': '1', Origin: new URL(baseURL!).origin }
}

export async function createBot(page: Page, baseURL: string | undefined, name: string): Promise<Bot> {
  const created = await page.request.post('/api/bots', { headers: headers(baseURL), data: { name } })
  expect(created.status()).toBe(201)
  return (await created.json()) as Bot
}

export async function seed(page: Page, baseURL: string | undefined, bot: Bot, item: Seed): Promise<Seeded> {
  const response = await page.request.post('/api/e2e/bot-items', { headers: headers(baseURL), data: { bot_id: bot.id, ...item } })
  expect(response.status(), await response.text()).toBe(201)
  return (await response.json()) as Seeded
}

// O banco vale para a execução toda: sai da tela antes de apagar.
export async function remove(page: Page, baseURL: string | undefined, ...ids: string[]) {
  await page.goto('about:blank')
  for (const id of ids) await page.request.delete(`/api/bots/${id}`, { headers: headers(baseURL) })
}

