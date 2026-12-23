import { createBot, remove, seed } from './bots-items-support'
import { expect, test } from './fixtures'

// A pergunta de um item do bot como cartão no fim do chat, e o link `[título](item:<n>)` levando ao painel.

test.describe('pergunta do bot no chat', () => {
  test.use({ viewport: { width: 1500, height: 900 } })

  test('aparece no chat, abre o item e some quando respondida', async ({ page, baseURL }, info) => {
    const bot = await createBot(page, baseURL, 'Bot Pergunta')
    try {
      await page.goto(`/bots/${bot.id}`)
      const card = page.getByTestId('chat-question')
      await expect(page.getByTestId('chat-composer-column')).toBeVisible()
      await expect(card).toHaveCount(0)

      // Chega com a tela aberta, sem recarregar.
      const item = await seed(page, baseURL, bot, {
        title: 'Busca e tarefas falhando por lentidão no servidor', status: 'needs_you',
        question: {
          text: 'Nas últimas 24h, a busca não respondeu a tempo **13 vezes**. Parece sobrecarga do servidor, mas ainda não confirmei.',
          ask: { prompt: 'Posso investigar o servidor de produção, só com leitura?', options: [{ label: 'Pode, só leitura' }, { label: 'Não, eu cuido disso' }], recommended: 0 },
        },
      })
      await expect(card).toHaveCount(1)
      await expect(card).toContainText('Pergunta de Bot Pergunta')
      await expect(card.getByTestId('ask-option')).toHaveCount(2)
      // Quem está no fim da conversa vê o cartão inteiro, até a última linha.
      await expect(card.getByTestId('ask-other-row')).toBeInViewport({ ratio: 1 })
      await page.screenshot({ path: info.outputPath('cartao.png') })
      // O campo de mensagem continua livre.
      await expect(page.getByTestId('chat-composer-column').locator('textarea')).toBeEnabled()

      // O link do cartão abre o item no painel, sem tirar o cartão do chat.
      await card.getByTestId('chat-question-item').click()
      await expect(page).toHaveURL(new RegExp(`/bots/${bot.id}\\?item=${item.uid}`))
      await expect(page.getByTestId('item-view')).toBeVisible()
      await expect(card).toHaveCount(1)

      await card.getByTestId('ask-option').first().click()
      await expect(card).toHaveCount(0)
      const comment = page.getByTestId('activity-comment').filter({ has: page.getByTestId('comment-who').filter({ hasText: 'Você' }) })
      await expect(comment).toContainText('Pode, só leitura')
      await expect(page.getByTestId('item-question')).toHaveCount(0)
      await page.reload()
      await expect(page.getByTestId('item-view')).toBeVisible()
      await expect(card).toHaveCount(0)
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })

  test('em tela estreita cabe inteiro, e a resposta escrita também vale', async ({ page, baseURL }, info) => {
    await page.setViewportSize({ width: 390, height: 800 })
    const bot = await createBot(page, baseURL, 'Bot Pergunta Estreita')
    try {
      await seed(page, baseURL, bot, {
        title: 'Item', status: 'needs_you',
        question: { text: 'Contexto.', ask: { prompt: 'Qual caminho?', options: [{ label: '/home/pessoa/um/caminho/muito/comprido/sem/nenhum/espaco/para/quebrar/a/linha' }] } },
      })
      await page.goto(`/bots/${bot.id}`)
      const card = page.getByTestId('chat-question')
      await expect(card).toBeVisible()
      await expect(card.getByTestId('ask-other-row')).toBeInViewport({ ratio: 1 })
      const box = (await card.boundingBox())!
      expect(box.x).toBeGreaterThanOrEqual(0)
      expect(box.x + box.width).toBeLessThanOrEqual(390)
      expect(await card.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true)
      await card.getByTestId('ask-other-row').click()
      await card.getByTestId('ask-other-input').fill('Outro caminho')
      await page.screenshot({ path: info.outputPath('estreita.png') })
      await card.getByTestId('ask-send-other').click()
      await expect(card).toHaveCount(0)
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })
})
