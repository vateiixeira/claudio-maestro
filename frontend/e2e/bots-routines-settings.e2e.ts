import { createBot, headers, remove } from './bots-items-support'
import { expect, test } from './fixtures'

// A configuração do Look around e da manutenção da memória, e a revisão da última arrumação (marco 53, tarefa 5).
// O banco vale para a execução toda: o bot criado aqui sai no `finally`.

interface BotRead { look_around: { every: string; focus?: string; on: boolean }; tidy_up: { on: boolean } }

test.describe('configurações das rotinas do bot', () => {
  test.use({ viewport: { width: 1500, height: 900 } })

  test('Look around: troca a frequência e o foco, e os dois sobrevivem ao recarregar', async ({ page, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Rotinas Look')
    try {
      await page.goto(`/bots/${bot.id}?panel=settings`)
      const look = page.getByTestId('look-around-section')
      await expect(look).toBeVisible()

      await look.getByRole('button', { name: 'Com que frequência' }).click()
      await page.getByRole('menuitemradio', { name: 'Duas vezes por dia, às 8h e às 13h' }).click()
      await expect(look.getByRole('button', { name: 'Com que frequência' })).toContainText('Duas vezes por dia')

      const focus = look.getByRole('textbox', { name: 'Procurar por' })
      await focus.fill('PRs esperando por mim')
      await focus.press('Enter')
      await expect.poll(async () => {
        const read = await page.request.get(`/api/bots/${bot.id}`, { headers: headers(baseURL) })
        return ((await read.json()) as BotRead).look_around.focus
      }).toBe('PRs esperando por mim')

      await page.reload()
      const again = page.getByTestId('look-around-section')
      await expect(again.getByRole('button', { name: 'Com que frequência' })).toContainText('Duas vezes por dia')
      await expect(again.getByRole('textbox', { name: 'Procurar por' })).toHaveValue('PRs esperando por mim')
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })

  test('manutenção da memória: desliga e religa, revisa a última arrumação e desfaz', async ({ page, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Rotinas Arrumação')
    try {
      await page.goto(`/bots/${bot.id}?panel=settings`)
      const tidy = page.getByTestId('tidy-up-section')
      await expect(tidy).toBeVisible()
      await expect(tidy.getByTestId('tidy-up-last')).toHaveText('Ainda não. A primeira vem depois de uma noite com conversas novas.')

      // Desligada, a seção mostra o texto "sobre"; religada, ele some.
      const toggle = tidy.getByTestId('tidy-up-on')
      await toggle.click()
      await expect(tidy.getByTestId('tidy-up-about')).toContainText('Junta repetições, marca fatos que mudaram')
      await toggle.click()
      await expect(tidy.getByTestId('tidy-up-about')).toHaveCount(0)
      await expect(tidy.getByRole('button', { name: 'Com que frequência' })).toBeVisible()

      // Uma arrumação que já rodou.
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

      await expect(tidy.getByTestId('tidy-up-last')).toContainText('levou 3 min · 8 mudanças')
      await tidy.getByRole('button', { name: 'Revisar' }).click()

      const review = page.getByRole('dialog')
      await expect(review).toBeVisible()
      await expect(review.getByTestId('review-subtitle')).toContainText('leu 4 conversas · levou 3 min')
      await expect(review.getByTestId('review-learned-title')).toHaveText('Aprendido nas conversas')
      await expect(review.getByTestId('review-learned')).toContainText('O cliente prefere respostas curtas')
      await expect(review.getByTestId('review-tidied-title')).toHaveText('Arrumado')
      const tidied = review.getByTestId('review-tidied')
      await expect(tidied).toContainText('Juntou 3 linhas repetidas')
      await expect(tidied).toContainText('Marcou como substituído: O cliente prefere respostas longas')
      await expect(tidied).toContainText('Guardou 1 linha em memory/deploy.md')
      await expect(tidied).toContainText('Moveu 2 linhas antigas para memory/archive.md')
      await expect(review.getByTestId('review-note')).toContainText('Desfazer devolve o MEMORY.md ao que era antes desta arrumação')

      await review.getByRole('button', { name: 'Desfazer arrumação' }).click()
      await expect(review.getByTestId('review-note')).toHaveText('Desfeito: o MEMORY.md voltou ao que era antes desta arrumação.')
      await expect(review.getByRole('button', { name: 'Desfazer arrumação' })).toBeDisabled()

      await review.getByRole('button', { name: 'Concluído' }).click()
      await expect(review).toHaveCount(0)
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })
})
