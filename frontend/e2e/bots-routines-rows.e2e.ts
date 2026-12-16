import { createBot, headers, remove } from './bots-items-support'
import { expect, test } from './fixtures'

// As linhas Arrumar memória e Look around no grupo Automações do bot (marco 53, tarefa 4).
// O banco vale para a execução toda: o bot criado aqui sai no `finally`.

test.describe('rotinas do bot no grupo Automações', () => {
  test.use({ viewport: { width: 1500, height: 900 } })

  test('mostra as duas linhas, pausa e retoma a arrumação, mostra a falha e abre as configurações', async ({ page, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Rotinas Linhas')
    try {
      await page.goto(`/bots/${bot.id}`)
      const group = page.getByTestId('bot-automations')
      const tidy = group.getByTestId('tidy-row')
      const look = group.getByTestId('look-row')
      await expect(tidy.getByTestId('tidy-name')).toHaveText('Arrumar memória')
      await expect(look.getByTestId('look-name')).toHaveText('Look around')
      await expect(tidy).not.toHaveAttribute('data-state', /.+/)
      await expect(tidy).toHaveCSS('opacity', '1')

      // Pausar esmaece a linha e diz "Pausada"; Retomar volta.
      await tidy.hover()
      await tidy.getByRole('button', { name: 'Pausar Arrumar memória' }).click()
      await expect(tidy).toHaveAttribute('data-state', 'paused')
      await expect(tidy).toHaveCSS('opacity', '0.6')
      await expect(tidy.getByTestId('routine-description')).toContainText('Pausada')
      await expect.poll(async () => {
        const read = await page.request.get(`/api/bots/${bot.id}`, { headers: headers(baseURL) })
        return ((await read.json()) as { tidy_up: { on: boolean } }).tidy_up.on
      }).toBe(false)
      await tidy.hover()
      await tidy.getByRole('button', { name: 'Retomar Arrumar memória' }).click()
      await expect(tidy).not.toHaveAttribute('data-state', 'paused')
      await expect(tidy).toHaveCSS('opacity', '1')
      await expect(tidy.getByRole('button', { name: 'Pausar Arrumar memória' })).toBeAttached()

      // Uma olhada que falhou aparece como "Falhou" na linha.
      const failure = await page.request.post('/api/e2e/bot-routine-failure', {
        headers: headers(baseURL), data: { botId: bot.id, kind: 'look', code: 'lookTimedOut' },
      })
      expect(failure.status(), await failure.text()).toBe(200)
      await expect(look).toHaveAttribute('data-state', 'failed')
      await expect(look.getByTestId('routine-description')).toContainText('Falhou. O último Look around foi parado depois de 10 min.')
      await expect(look.getByTestId('look-name')).toHaveAccessibleName('Look around, Falhou')

      // Clicar na linha abre as configurações na seção do Look around.
      await look.getByTestId('look-name').click()
      await expect(page).toHaveURL(/panel=settings/)
      await expect(page).toHaveURL(/section=look-around/)
      await expect(page.getByTestId('bot-settings')).toBeVisible()
      await expect(page.getByTestId('look-around-title')).toBeFocused()
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })
})
