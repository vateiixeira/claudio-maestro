import { createAutomation, saveNotStarted, seedAutomationChat, tomorrow } from './automations-support'
import { createBot, remove } from './bots-items-support'
import { expect, test } from './fixtures'

// As linhas de automação no chat do bot (marco 52, tarefa 5).
// Cada teste cria o próprio bot e o apaga no `finally`.

test.describe('automações no chat do bot', () => {
  test.use({ viewport: { width: 1500, height: 900 } })

  test('o cartão de revisão liga, roda e continua no lugar ao recarregar', async ({ page, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Cartão Automação')
    try {
      // Roda no Home Chat (runsIn "chat" sem chat escolhido), onde o cartão e a linha do run ficam lado a lado.
      const automation = await createAutomation(page, baseURL, bot, 'Resumo do cartão', { enabled: false, runsIn: 'chat', prompt: 'Faça o resumo do dia' })
      await seedAutomationChat(page, baseURL, {
        sessionId: bot.chat_session_id,
        id: `automation-saved:${automation.id}:e2e`,
        text: 'Automação criada: Resumo do cartão',
        payload: {
          presentation: 'automation-saved', kind: 'created',
          automation: {
            id: automation.id, name: 'Resumo do cartão', dtstart: Date.now(), rrule: 'FREQ=DAILY;BYHOUR=18;BYMINUTE=30',
            on: null, botId: bot.id, once: null, enabled: false, nextRunAt: null, timezone: 'America/Sao_Paulo',
          },
        },
      })

      await page.goto(`/bots/${bot.id}`)
      const saved = page.locator('[data-test="automation-row"][data-kind="saved"]')
      await expect(saved).toHaveCount(1)
      await expect(saved.getByTestId('automation-row-summary')).toHaveText('Automação criada, Resumo do cartão, Pausada')
      await expect(saved.getByTestId('automation-row-note')).toContainText('resultados em cada execução')
      await expect(saved.getByTestId('automation-row-note')).toContainText('pausada')

      await saved.getByTestId('automation-row-toggle').click()
      await expect(saved.getByTestId('card-details')).toBeVisible()
      await expect(saved.getByTestId('card-no-runs')).toHaveText('Nenhuma execução ainda')
      await expect(saved.getByTestId('card-prompt')).toHaveText('Faça o resumo do dia')

      // A chave liga a automação (o cartão relê e a nota deixa de dizer "pausada").
      const toggle = saved.getByTestId('card-toggle')
      await toggle.click()
      await expect(saved.getByTestId('automation-row-summary')).not.toContainText('Pausada')
      await expect(saved.getByTestId('automation-row-note')).not.toContainText('pausada')

      // Rodar agora: a linha do run chega com a resposta do agente falso.
      await saved.getByTestId('card-run-now').click()
      const run = page.locator('[data-test="automation-row"][data-kind="run"]')
      await expect(run).toHaveCount(1)
      await expect(run.getByTestId('automation-row-summary')).toContainText('Rodar agora, Resumo do cartão')
      await expect(page.getByText(/Resposta de teste:.*Faça o resumo do dia/s).first()).toBeVisible()

      // Ao recarregar, o cartão e a linha continuam, na mesma ordem.
      await page.reload()
      const rows = page.locator('[data-test="automation-row"][data-mark]')
      await expect(rows).toHaveCount(2)
      await expect(rows.nth(0)).toHaveAttribute('data-kind', 'saved')
      await expect(rows.nth(0).getByTestId('automation-row-summary')).toContainText('Automação criada, Resumo do cartão')
      await expect(rows.nth(1).getByTestId('automation-row-summary')).toContainText('Rodar agora, Resumo do cartão')
      await expect(page.getByText(/Resposta de teste:.*Faça o resumo do dia/s).first()).toBeVisible()
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })

  test('o run que não começou volta com "Enviar de novo", uma vez só', async ({ page, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Run Não Começou')
    try {
      const wait = await createAutomation(page, baseURL, bot, 'Esperar a resposta', { waitBy: tomorrow(), runsIn: 'chat' })
      const runId = 'e2e-run-not-started'
      const text = 'Instruções do run que não começou'
      saveNotStarted(bot as never, { runId, automationId: wait.id, name: wait.name, text, error: 'O chat estava ocupado', at: Date.now() })
      await seedAutomationChat(page, baseURL, {
        sessionId: bot.chat_session_id,
        id: `not-started:${runId}`,
        text: 'Não começou',
        payload: {
          presentation: 'automation-run-not-started',
          run: {
            runId, trigger: 'scheduled', instructionsLength: text.length,
            automation: { id: wait.id, name: wait.name, dtstart: Date.now(), rrule: '', on: [], botId: bot.id, once: { by: tomorrow() } },
          },
          error: 'O chat estava ocupado', text, at: Date.now(),
        },
      })

      await page.goto(`/bots/${bot.id}`)
      const row = page.locator('[data-test="automation-row"][data-kind="run"][data-state="not-started"]')
      await expect(row.getByTestId('automation-row-summary')).toContainText('Não começou, Esperar a resposta')
      await row.getByTestId('automation-row-toggle').click()
      await expect(row.getByTestId('run-error')).toHaveText('O chat estava ocupado')
      await expect(row.getByTestId('run-instructions')).toContainText(text)

      await row.getByTestId('run-send-again').click()
      await expect(row.getByTestId('run-sent-again')).toHaveText('Enviado de novo')
      await expect(row.getByTestId('run-send-again')).toHaveCount(0)
      // O texto foi para o chat e o agente falso respondeu.
      await expect(page.getByText(/Resposta de teste:.*Instruções do run que não começou/s).first()).toBeVisible()
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })
})
