import type { Page } from '@playwright/test'
import { expect, test } from './fixtures'

const HEADERS = { 'X-Maestro': '1' }

interface Bot { id: string; name: string; chat_session_id: string }

function headers(baseURL: string | undefined) {
  return { ...HEADERS, Origin: new URL(baseURL!).origin }
}

async function createBot(page: Page, baseURL: string | undefined, name: string): Promise<Bot> {
  const created = await page.request.post('/api/bots', { headers: headers(baseURL), data: { name } })
  expect(created.status()).toBe(201)
  return (await created.json()) as Bot
}

// O banco vale para a execução toda: sai da tela antes de apagar.
async function remove(page: Page, baseURL: string | undefined, ...ids: string[]) {
  await page.goto('about:blank')
  for (const id of ids) await page.request.delete(`/api/bots/${id}`, { headers: headers(baseURL) })
}

test('o Home Chat tem nome próprio nas listas e o antigo vira chat lateral só de leitura', async ({ page, baseURL }) => {
  const bot = await createBot(page, baseURL, 'Bot Onda Home')
  const kickoff = /Maestro: você acabou de ser criado/
  try {
    await page.goto('/inicio')
    const group = page.getByRole('region', { name: 'Conversas abertas' }).locator(`[data-bot-id="${bot.id}"]`)
    const row = group.getByTestId('project-session')
    await expect(row).toHaveCount(1)
    await expect(row).toContainText('Home Chat')
    await expect(row).not.toContainText(kickoff)
    // No Início também, sem o texto do kickoff.
    const start = page.locator(`a[href="/bots/${bot.id}?chat=${bot.chat_session_id}"]`).filter({ hasText: 'Home Chat' })
    await expect(start.first()).toBeVisible()
    await expect(page.getByTestId('start-with-you').getByText(kickoff)).toHaveCount(0)

    // Um Novo Home Chat (com a confirmação padrão): o antigo vira chat lateral, com um título que não é o kickoff.
    await page.goto(`/bots/${bot.id}`)
    await page.getByRole('button', { name: 'Chats laterais com Bot Onda Home' }).click()
    await page.getByRole('menuitem', { name: /Novo Home Chat/ }).click()
    await page.getByRole('dialog', { name: 'Começar um novo Home Chat?' }).getByRole('button', { name: 'Começar do zero' }).click()
    await expect(page).toHaveURL(new RegExp(`/bots/${bot.id}\\?chat=`))
    await expect(group.getByTestId('project-session').filter({ hasText: 'Home Chat' })).toHaveCount(1)
    await expect(group).not.toContainText(kickoff)
    const chats = (await (await page.request.get(`/api/bots/${bot.id}/chats?include_closed=true`, { headers: headers(baseURL) })).json()) as Array<{ sessionId: string; title: string | null }>
    const old = chats.find((c) => c.sessionId === bot.chat_session_id)
    expect(old).toBeDefined()
    expect(old!.title ?? '').not.toMatch(kickoff)

    // Link frio para o chat antigo: abre a conversa e o compositor é só leitura.
    await page.goto(`/bots/${bot.id}?chat=${bot.chat_session_id}`)
    await expect(page.getByTestId('composer-closed')).toContainText('Chat fechado. Ele não recebe mais mensagens.')
    await expect(page.getByRole('combobox', { name: 'Mensagem para a sessão' })).toHaveCount(0)
  } finally {
    await remove(page, baseURL, bot.id)
  }
})

test('o ?chat= de outro bot abre o Home Chat do bot da página', async ({ page, baseURL }) => {
  const a = await createBot(page, baseURL, 'Bot Onda Ana')
  const b = await createBot(page, baseURL, 'Bot Onda Beto')
  try {
    await page.goto(`/bots/${a.id}?chat=${b.chat_session_id}`)
    await expect(page.getByRole('button', { name: 'Abrir a página de Bot Onda Ana' })).toBeVisible()
    await expect(page).toHaveURL(new RegExp(`/bots/${a.id}(\\?chat=${a.chat_session_id})?$`))
    await expect(page.getByRole('combobox', { name: 'Mensagem para a sessão' })).toBeVisible()
  } finally {
    await remove(page, baseURL, a.id, b.id)
  }
})

test('com "Ativar bots" desligado somem a seção e os chats de bot; a página avisa; a conversa vira comum', async ({ page, baseURL }) => {
  const bot = await createBot(page, baseURL, 'Bot Onda Desligado')
  let off = false
  try {
    await page.goto('/preferencias?aba=bots')
    const enable = page.getByRole('switch', { name: 'Ativar bots' })
    await expect(enable).toBeChecked()
    await enable.click()
    off = true
    await expect(enable).not.toBeChecked()

    await page.getByRole('link', { name: 'Início', exact: true }).first().click()
    await expect(page).toHaveURL(/\/inicio$/)
    await expect(page.locator(`a[href^="/bots/${bot.id}"]`)).toHaveCount(0)
    await expect(page.getByText('Bot Onda Desligado')).toHaveCount(0)
    await expect(page.getByRole('button', { name: 'Novo bot' })).toHaveCount(0)

    // A página do bot leva ao Início com o aviso.
    await page.goto(`/bots/${bot.id}`)
    await expect(page).toHaveURL(/\/inicio$/)
    await expect(page.getByText('Os bots estão desligados em Preferências › Bots.')).toBeVisible()

    // A conversa do bot, por /sessions/:id, abre como conversa comum.
    await page.goto(`/sessions/${bot.chat_session_id}`)
    await expect(page).toHaveURL(new RegExp(`/sessions/${bot.chat_session_id}$`))
    await expect(page.getByRole('button', { name: 'Abrir a página de Bot Onda Desligado' })).toHaveCount(0)
    await expect(page.getByTestId('composer-paused')).toHaveCount(0)
    await expect(page.getByTestId('composer-closed')).toHaveCount(0)
  } finally {
    if (off) {
      await page.goto('/preferencias?aba=bots')
      const enable = page.getByRole('switch', { name: 'Ativar bots' })
      if (!(await enable.isChecked())) await enable.click()
      await expect(enable).toBeChecked()
    }
    await remove(page, baseURL, bot.id)
  }
})
