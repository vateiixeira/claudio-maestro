import type { Page } from '@playwright/test'
import { createBot, headers, remove } from './bots-items-support'
import { expect, openMoreSheet, test } from './fixtures'

// As Sugestões do bot e o contador na barra lateral (marco 53, tarefa 3).
// O banco vale para a execução toda: o bot criado aqui sai no `finally`.

async function seedSuggestions(page: Page, baseURL: string | undefined, botId: string) {
  const response = await page.request.post('/api/e2e/bot-suggestions', {
    headers: headers(baseURL),
    data: {
      botId,
      suggestions: [
        { title: 'Revisar o PR da loja', why: 'Está esperando você há dois dias.', ask: 'Revise o PR da loja e me diga o que falta.', link: 'https://github.com/acme/loja/pull/12' },
        { title: 'Limpar os itens parados', why: 'Três itens sem andamento.', ask: 'Veja os itens parados e proponha o que fazer.' },
      ],
    },
  })
  expect(response.status(), await response.text()).toBe(200)
}

test.describe('Sugestões do bot', () => {
  test.use({ viewport: { width: 1500, height: 900 } })

  test('o contador abre as Sugestões; Começar deixa o texto no chat e Dispensar tira a outra', async ({ page, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Sugestões')
    try {
      await page.goto('/inbox')
      await seedSuggestions(page, baseURL, bot.id)

      const row = page.getByTestId('bot-row').filter({ hasText: 'Bot Sugestões' })
      const count = row.getByTestId('suggestions-count')
      await expect(count).toHaveText('2')
      await expect(count).toHaveAccessibleName('2 sugestões novas, clique para ver')

      // O clique abre o bot, mostra a seção e o contador some.
      await count.click()
      await expect(page).toHaveURL(new RegExp(`/bots/${bot.id}`))
      const section = page.getByTestId('bot-suggestions')
      await expect(section).toBeVisible()
      await expect(section.getByTestId('suggestions-title')).toHaveText('Sugestões')
      await expect(section.getByTestId('suggestion-row')).toHaveCount(2)
      const pr = section.getByTestId('suggestion-row').filter({ hasText: 'Revisar o PR da loja' })
      await expect(pr.getByTestId('suggestion-github')).toBeVisible()
      await expect(pr.getByRole('link')).toHaveAttribute('href', 'https://github.com/acme/loja/pull/12')
      await expect(count).toHaveCount(0)

      // Começar põe o texto no campo da conversa principal, sem enviar.
      await pr.getByRole('button', { name: 'Começar “Revisar o PR da loja”' }).click()
      const composer = page.getByRole('combobox', { name: 'Mensagem', exact: true })
      await expect(composer).toHaveValue('Revise o PR da loja e me diga o que falta.')
      await expect(page.getByTestId('user-message')).toHaveCount(0)

      // A sugestão começada saiu da lista; Dispensar tira a outra e a seção some.
      await expect(section.getByTestId('suggestion-row')).toHaveCount(1)
      await expect(section.getByTestId('suggestion-title')).toHaveText('Limpar os itens parados')
      await section.getByRole('button', { name: 'Dispensar “Limpar os itens parados”' }).click()
      await expect(section).toHaveCount(0)
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })

  test('com a tela estreita, o contador na folha "Mais" abre as Sugestões', async ({ page, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Sugestões Estreita')
    try {
      await page.setViewportSize({ width: 900, height: 800 })
      await page.goto('/inbox')
      await seedSuggestions(page, baseURL, bot.id)

      const sheet = await openMoreSheet(page)
      const count = sheet.getByTestId('bot-row').filter({ hasText: 'Bot Sugestões Estreita' }).getByTestId('suggestions-count')
      await expect(count).toHaveText('2')
      await count.click()

      // Sem clicar em mais nada: a gaveta abre no Início e as Sugestões aparecem.
      await expect(page).toHaveURL(new RegExp(`/bots/${bot.id}`))
      const drawer = page.getByTestId('bot-drawer')
      await expect(drawer).toBeVisible()
      const section = drawer.getByTestId('bot-suggestions')
      await expect(section).toBeVisible()
      await expect(section.getByTestId('suggestion-row')).toHaveCount(2)
      await expect(count).toHaveCount(0)
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })

  test('desligar a ronda pelo PATCH não deixa erro na tela', async ({ page, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Sugestões Off')
    try {
      await page.goto('/inbox')
      await seedSuggestions(page, baseURL, bot.id)
      await page.goto(`/bots/${bot.id}`)
      await expect(page.getByTestId('bot-suggestions').getByTestId('suggestion-row')).toHaveCount(2)

      const patched = await page.request.patch(`/api/bots/${bot.id}`, { headers: headers(baseURL), data: { look_around: { on: false } } })
      expect(patched.status(), await patched.text()).toBe(200)

      // A linha continua no grupo Automações, pausada; a tela não mostra alerta nem erro.
      await expect(page.getByTestId('look-row')).toHaveAttribute('data-state', 'paused')
      await expect(page.getByRole('alert')).toHaveCount(0)
      await expect(page.getByTestId('bot-automations')).toBeVisible()
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })
})
