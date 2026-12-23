import { createBot, headers, remove } from './bots-items-support'
import { expect, test } from './fixtures'

// A linha "Memória arrumada" na conversa principal e o autor "Arrumação" no Histórico da Memória (marco 53, tarefa 6).
// O banco vale para a execução toda: o bot criado aqui sai no `finally`.

test.describe('nota da arrumação da memória na conversa principal', () => {
  test.use({ viewport: { width: 1500, height: 900 } })

  test('mostra a nota, abre a revisão, leva ao Histórico com o autor Arrumação e sobrevive ao recarregar', async ({ page, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Nota Arrumação')
    try {
      const seeded = await page.request.post('/api/e2e/bot-tidy-last', {
        headers: headers(baseURL),
        data: {
          botId: bot.id,
          before: ['- O cliente prefere respostas longas', '- A loja abre às 9h', '- Deploy às sextas'],
          after: ['- O cliente prefere respostas curtas', '- A loja abre às 9h'],
          summary: {
            learned: ['O cliente prefere respostas curtas'],
            replaced: ['O cliente prefere respostas longas'],
            filed: [{ topic: 'deploy', count: 1 }],
            moved: 2,
            merged: 3,
          },
          chats: 4,
          tookMs: 180000,
        },
      })
      expect(seeded.status(), await seeded.text()).toBe(200)

      await page.goto(`/bots/${bot.id}`)
      const note = page.getByTestId('tidy-note')
      await expect(note).toContainText('Memória arrumada')
      await expect(note).toContainText('8 mudanças')

      await note.getByRole('button', { name: 'Revisar 8 mudanças' }).click()
      const review = page.getByRole('dialog')
      await expect(review).toBeVisible()
      await review.getByRole('button', { name: 'Abrir o histórico' }).click()

      await expect(page).toHaveURL(/panel=settings/)
      await expect(review).toHaveCount(0)
      // "Abrir o histórico" já abre a aba Histórico da Memória, sem clique a mais.
      await expect(page).toHaveURL(/section=memory-history/)
      await expect(page.getByTestId('memory-tab-history')).toHaveAttribute('aria-selected', 'true')
      await expect(page.getByTestId('history-author').first()).toContainText('Arrumação')

      await page.goto(`/bots/${bot.id}`)
      await page.reload()
      await expect(page.getByTestId('tidy-note')).toContainText('Memória arrumada, 8 mudanças')
      await expect(page.getByTestId('tidy-note')).toHaveCount(1)
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })
})
