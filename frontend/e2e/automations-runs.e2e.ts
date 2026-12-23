import { createAutomation } from './automations-support'
import { createBot, remove } from './bots-items-support'
import { expect, test } from './fixtures'

// O histórico e a página de um run de automação (marco 52, tarefa 7). O agente falso do E2E responde
// "Resposta de teste: <prompt>", e a automação de bot com `runsIn = new` abre uma conversa nova a cada run.

test.describe('histórico e página do run', () => {
  test.use({ viewport: { width: 1500, height: 900 } })

  test('Rodar agora duas vezes, histórico, página do run, Ver conversa e Esc', async ({ page, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Runs Automações')
    try {
      const prompt = 'Diga oi no spec de runs'
      const automation = await createAutomation(page, baseURL, bot, 'Automação dos runs', { prompt, runsIn: 'new' })

      await page.goto(`/automacoes?automation=${automation.id}`)
      const runNow = page.getByTestId('automation-run-now')
      await runNow.click()
      await expect(page.getByTestId('recent-run')).toHaveCount(1)
      await runNow.click()
      await expect(page.getByTestId('recent-run')).toHaveCount(2)

      const all = page.getByTestId('automation-all-runs')
      await expect(all).toHaveText('Todas as 2 execuções')
      await all.click()

      // Histórico: resumo, colunas, duas linhas concluídas.
      await expect(page).toHaveURL(new RegExp(`/automacoes/${automation.id}/runs$`))
      await expect(page.getByTestId('history-name')).toHaveText('Automação dos runs')
      await expect(page.getByTestId('history-summary')).toHaveText('2 execuções, 2 deram certo')
      await expect(page.getByTestId('history-columns')).toContainText('Execução')
      await expect(page.getByTestId('history-columns')).toContainText('Resultado')
      const rows = page.getByTestId('history-run')
      await expect(rows).toHaveCount(2)
      await expect(rows.getByTestId('history-run-result')).toHaveText(['Deu certo', 'Deu certo'])
      await expect(page.getByTestId('history-more')).toHaveCount(0)

      // A página do run: título, pílula, gatilho, saída do agente falso.
      await rows.first().click()
      await expect(page).toHaveURL(/\/automacoes\/runs\/[^/]+$/)
      await expect(page.getByTestId('run-title')).toHaveText('Execução 2')
      await expect(page.getByTestId('run-status')).toHaveText('Deu certo')
      await expect(page.getByTestId('run-meta')).toContainText('A pedido')
      await expect(page.getByTestId('run-output-title')).toHaveText('Resposta')
      await expect(page.getByTestId('run-output-body')).toContainText(`Resposta de teste: ${prompt}`)
      await expect(page.getByTestId('run-rerun')).toHaveCount(0)
      await expect(page.getByTestId('run-back')).toHaveText('Automação dos runs')

      // Ver conversa abre a conversa do run (a do agente falso responde ao prompt); Esc volta ao run.
      const runUrl = page.url()
      await page.getByTestId('run-view-conversation').click()
      await expect(page).not.toHaveURL(/\/automacoes/)
      await expect(page.getByText(`Resposta de teste: ${prompt}`).first()).toBeVisible()
      await page.goBack()
      await expect(page).toHaveURL(runUrl)

      // Esc volta à página de onde veio: o histórico.
      await expect(page.getByTestId('run-title')).toBeVisible()
      await page.keyboard.press('Escape')
      await expect(page).toHaveURL(new RegExp(`/automacoes/${automation.id}/runs$`))
      await expect(page.getByTestId('history-run')).toHaveCount(2)

      // Abrir a automação leva ao detalhe.
      await rows.last().click()
      await expect(page.getByTestId('run-title')).toHaveText('Execução 1')
      await page.getByTestId('run-open-automation').click()
      await expect(page).toHaveURL(new RegExp(`/automacoes\\?automation=${automation.id}`))
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })

  test('um run que não existe mostra o aviso e o caminho de volta', async ({ page, consoleErrors }) => {
    await page.goto('/automacoes/runs/00000000-0000-4000-8000-000000000000')
    await expect(page.getByTestId('run-not-found')).toContainText('Esta execução não existe mais')
    await page.getByTestId('run-go-back').click()
    await expect(page).toHaveURL(/\/automacoes$/)
    await expect(page.getByTestId('automations-page')).toBeVisible()
    // O navegador registra o 404 da leitura do run: é a resposta esperada, e só ela pode sobrar no console.
    expect(consoleErrors.length).toBeGreaterThan(0)
    consoleErrors.splice(0, consoleErrors.length, ...consoleErrors.filter((m) => !m.includes('status of 404')))
  })
})
