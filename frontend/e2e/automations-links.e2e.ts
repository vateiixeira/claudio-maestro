import { createBot, remove, seed } from './bots-items-support'
import { createAutomation, linkItemToAutomation } from './automations-support'
import { expect, test } from './fixtures'

// Itens e conversas ligados às automações (marco 52, tarefa 9).
// Cada teste cria o próprio bot e o apaga no `finally`.

test.describe('automações nos itens e nas conversas do bot', () => {
  test.use({ viewport: { width: 1500, height: 900 } })

  test('o chip da automação no item abre a página já na automação', async ({ page, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Link Automação')
    try {
      const automation = await createAutomation(page, baseURL, bot, 'Resumo do link', { enabled: false })
      const item = await seed(page, baseURL, bot, { title: 'Item com automação' })
      linkItemToAutomation(bot as never, item.uid, automation.id)

      await page.goto(`/bots/${bot.id}?item=${item.uid}`)
      const chip = page.getByTestId('link-automation')
      await expect(chip).toHaveText('Resumo do link, pausada')
      await expect(page.getByTestId('link-automation-icon')).toBeVisible()

      await chip.click()
      await expect(page).toHaveURL(new RegExp(`/automacoes\\?automation=${automation.id}`))
      await expect(page.getByTestId('automation-detail')).toContainText('Resumo do link')
      await expect(page.getByTestId('automation-detail-state')).toHaveText('Pausada')
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })

  test('Rodar agora numa automação que roda em conversa nova põe "Execução de automação" na aba Conversas', async ({ page, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Run Automação')
    try {
      const automation = await createAutomation(page, baseURL, bot, 'Run manual', { runsIn: 'new', enabled: false })
      await page.goto(`/automacoes?automation=${automation.id}`)
      // Sair da página antes da resposta cancelaria o pedido.
      const started = page.waitForResponse((r) => r.request().method() === 'POST' && r.url().endsWith(`/api/automations/${automation.id}/run`))
      await page.getByTestId('automation-run-now').click()
      expect((await started).ok()).toBeTruthy()

      await page.goto(`/bots/${bot.id}`)
      await page.getByRole('tab', { name: 'Conversas' }).or(page.getByRole('button', { name: 'Conversas' })).first().click()
      const row = page.getByTestId('chat-row').filter({ has: page.getByTestId('chat-run-icon') })
      await expect(row).toHaveCount(1)
      await expect(row.getByTestId('chat-kind')).toHaveText('Execução de automação')
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })
})
