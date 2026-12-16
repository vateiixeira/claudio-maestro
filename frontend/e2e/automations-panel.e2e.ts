import { createAutomation, tomorrow } from './automations-support'
import { createBot, headers, remove } from './bots-items-support'
import { expect, test } from './fixtures'

// O grupo Automações no painel do bot (marco 52, tarefa 4).
// O banco vale para a execução toda: o spec que marca "Não perguntar de novo" devolve a preferência no `finally`.

test.describe('grupo Automações no painel do bot', () => {
  test.use({ viewport: { width: 1500, height: 900 } })

  test('mostra a automação e a espera; Retomar, Rodar agora, Cancelar a espera e Apagar', async ({ page, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Painel Automações')
    try {
      const daily = await createAutomation(page, baseURL, bot, 'Resumo diário', { enabled: false })
      await createAutomation(page, baseURL, bot, 'Esperar a revisão', { waitBy: tomorrow() })

      await page.goto(`/bots/${bot.id}`)
      const group = page.getByTestId('bot-automations')
      await expect(group.getByTestId('automations-title')).toHaveText('Automações')
      const row = group.getByTestId('automation-row')
      const wait = group.getByTestId('wait-row')
      await expect(row).toHaveCount(1)
      await expect(row.getByTestId('automation-name')).toHaveText('Resumo diário')
      await expect(row).toHaveAttribute('data-state', 'paused')
      await expect(wait).toHaveCount(1)
      await expect(wait.getByTestId('wait-name')).toHaveText('Esperar a revisão')

      // Retomar liga a automação.
      await row.getByTestId('automation-toggle').click()
      await expect(row.getByTestId('automation-toggle')).toHaveAttribute('aria-label', 'Pausar Resumo diário')
      await expect(row).not.toHaveAttribute('data-state', 'paused')

      // Rodar agora, pelo menu da linha.
      await row.hover()
      await row.getByTestId('more-menu').click()
      await page.getByRole('menuitem', { name: 'Rodar agora' }).click()
      await expect(page.getByText('Run da automação na fila.')).toBeVisible()

      // Cancelar a espera tira a linha, sem confirmação.
      await wait.getByTestId('wait-cancel').click()
      await expect(wait).toHaveCount(0)
      await expect(page.getByTestId('confirm-ok')).toHaveCount(0)
      await expect(row).toHaveCount(1)

      // Apagar pergunta; com "Não perguntar de novo" o próximo Apagar não pergunta mais.
      await row.hover()
      await row.getByTestId('more-menu').click()
      await page.getByRole('menuitem', { name: 'Apagar' }).click()
      await expect(page.getByTestId('automation-delete-body')).toHaveText('Apagar Resumo diário e o histórico de runs.')
      await page.getByTestId('dont-ask').check()
      await page.getByTestId('confirm-ok').click()
      await expect(row).toHaveCount(0)
      await expect(group.getByTestId('automations-empty')).toContainText('Peça a Bot Painel Automações no chat')
      expect((await page.request.get(`/api/automations/${daily.id}`, { headers: headers(baseURL) })).status()).toBe(404)

      const second = await createAutomation(page, baseURL, bot, 'Segunda automação', { enabled: false })
      await page.reload()
      await expect(row).toHaveCount(1)
      await row.hover()
      await row.getByTestId('more-menu').click()
      await page.getByRole('menuitem', { name: 'Apagar' }).click()
      await expect(row).toHaveCount(0)
      await expect(page.getByTestId('confirm-ok')).toHaveCount(0)
      expect((await page.request.get(`/api/automations/${second.id}`, { headers: headers(baseURL) })).status()).toBe(404)
    } finally {
      await page.request.put('/api/bots/settings', { headers: headers(baseURL), data: { confirm_delete_automation: true } })
      await remove(page, baseURL, bot.id)
    }
  })
})
