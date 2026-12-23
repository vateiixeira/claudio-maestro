import type { Page } from '@playwright/test'
import { createBot, headers, remove, seed } from './bots-items-support'
import { expect, test } from './fixtures'

// Itens Needs you dos bots na Caixa: linha, painel da página do item, contador do cabeçalho (marco 49, tarefa 8).
// O aviso do navegador "{bot} perguntou a você" só tem teste de unidade. Cada teste cria o próprio bot e o apaga no `finally`.

const ask = (prompt: string) => ({ prompt, options: [{ label: 'Azul' }, { label: 'Verde', detail: 'mais viva' }], recommended: 1 })
const rows = (page: Page, bot: string) => page.getByTestId('inbox-item-row').filter({ hasText: bot })
// O contador fica ao lado de "Caixa", no cabeçalho, e some quando é zero.
const count = async (page: Page) => ((await page.getByTestId('inbox-count').count()) ? Number(await page.getByTestId('inbox-count').textContent()) : 0)
const panel = (page: Page) => page.getByTestId('inbox-item-panel')

test.describe('itens dos bots na Caixa', () => {
  test.use({ viewport: { width: 1500, height: 900 } })

  test('linha só nas abas Espera você e Todas, com bot, título e pergunta', async ({ page, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Inbox Linha')
    try {
      const item = await seed(page, baseURL, bot, { title: 'Escolher cor', status: 'needs_you', question: { text: 'Qual cor?\nSegunda linha', ask: ask('Qual cor?') } })
      await seed(page, baseURL, bot, { title: 'Sem pergunta', status: 'in_progress' })
      await page.goto('/inbox?aba=pede-voce')
      const row = rows(page, 'Bot Inbox Linha')
      await expect(row).toHaveCount(1)
      await expect(row.getByTestId('inbox-item-bot')).toHaveText('Bot Inbox Linha')
      await expect(row.getByTestId('inbox-item-title')).toHaveText('Escolher cor')
      await expect(row.getByTestId('inbox-item-context')).toHaveText(`#${item.number}, Qual cor?`)
      await expect(row.getByRole('button', { name: `Bot Inbox Linha: item ${item.number}, Escolher cor` })).toBeVisible()

      await page.goto('/inbox?aba=todas')
      await expect(rows(page, 'Bot Inbox Linha')).toHaveCount(1)
      for (const aba of ['nao-lidas', 'em-execucao', 'para-revisar', 'pode-fechar', 'depois']) {
        await page.goto(`/inbox?aba=${aba}`)
        await expect(page.getByRole('tab', { selected: true })).toBeVisible()
        await expect(rows(page, 'Bot Inbox Linha')).toHaveCount(0)
      }
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })

  test('Enter e clique abrem o painel; responder pela resposta rápida tira a linha e baixa o contador', async ({ page, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Inbox Painel')
    try {
      await page.goto('/inbox?aba=pede-voce')
      await expect(page.getByTestId('inbox-tab').first()).toBeVisible()
      await page.waitForLoadState('networkidle')
      const before = await count(page)
      const item = await seed(page, baseURL, bot, { title: 'Escolher forma', status: 'needs_you', question: { text: 'Qual forma?', ask: ask('Qual forma?') } })
      const row = rows(page, 'Bot Inbox Painel')
      await expect(row).toHaveCount(1)
      await expect(page.getByTestId('inbox-count')).toHaveText(String(before + 1))
      await page.waitForLoadState('networkidle')

      // j/k chegam à linha do item: o cursor passa por todas até ela ficar marcada; Enter abre o painel.
      await page.getByRole('listbox', { name: 'Conversas e itens que esperam você' }).focus()
      for (let i = 0; i < before + 2; i++) {
        if (await row.getAttribute('data-focused') === 'true') break
        await page.keyboard.press('j')
      }
      await expect(row).toHaveAttribute('data-focused', 'true')
      await page.keyboard.press('Enter')
      await expect(panel(page)).toBeVisible()
      await expect(panel(page)).toHaveAccessibleName(`Item ${item.number} de Bot Inbox Painel`)
      await expect(panel(page).getByTestId('item-title')).toContainText('Escolher forma')
      await expect(panel(page).getByTestId('inbox-panel-close')).toHaveAccessibleName('Fechar')
      await expect(panel(page).getByTestId('item-back')).toHaveAccessibleName('Fechar')

      // Esc fecha e o foco volta à linha.
      await panel(page).getByTestId('item-title').click()
      await page.keyboard.press('Escape')
      await expect(panel(page)).toHaveCount(0)
      await expect(row.getByTestId('inbox-item-open')).toBeFocused()

      // Clique abre de novo; a resposta rápida responde.
      await row.getByTestId('inbox-item-open').click()
      await expect(panel(page)).toBeVisible()
      const question = panel(page).getByTestId('item-question')
      await expect(question.getByTestId('ask-option').first()).toContainText('Verde')
      await question.getByTestId('ask-option').first().click()
      await expect(question).toHaveCount(0)
      await expect(panel(page).getByTestId('activity-comment').filter({ hasText: 'Verde' })).not.toHaveCount(0)
      // A linha sai da Caixa e o contador desce; o painel continua aberto.
      await expect(row).toHaveCount(0)
      // O que sobra no contador são só as conversas (o bot respondeu na Home Chat): igual às linhas de sessão da aba.
      await expect.poll(() => count(page)).toBe(await page.getByRole('listbox', { name: 'Conversas e itens que esperam você' }).getByRole('option').count())
      await expect(panel(page)).toBeVisible()
      await panel(page).getByTestId('inbox-panel-close').click()
      await expect(panel(page)).toHaveCount(0)
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })

  test('no painel, a tecla 1 com o foco na pergunta envia a resposta; com duas decisões, 1 e 1 (M2)', async ({ page, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Inbox Tecla')
    try {
      await seed(page, baseURL, bot, { title: 'Tecla simples', status: 'needs_you', question: { text: 'Qual cor?', ask: ask('Qual cor?') } })
      await seed(page, baseURL, bot, {
        title: 'Tecla dupla',
        status: 'needs_you',
        question: {
          text: 'Duas decisões',
          asks: [
            { prompt: 'Qual cor?', options: [{ label: 'Azul' }, { label: 'Verde' }] },
            { prompt: 'Qual forma?', options: [{ label: 'Círculo' }, { label: 'Quadrado' }] },
          ],
        },
      })
      await page.goto('/inbox?aba=pede-voce')
      const simple = rows(page, 'Bot Inbox Tecla').filter({ hasText: 'Tecla simples' })
      const double = rows(page, 'Bot Inbox Tecla').filter({ hasText: 'Tecla dupla' })
      await expect(simple).toHaveCount(1)
      await expect(double).toHaveCount(1)

      await simple.getByTestId('inbox-item-open').click()
      await expect(panel(page).getByTestId('item-question')).toBeVisible()
      await panel(page).getByTestId('item-title').click()
      const sent = page.waitForRequest((r) => r.method() === 'POST' && /\/comments/.test(r.url()))
      await page.keyboard.press('1')
      await sent
      await expect(panel(page).getByTestId('item-question')).toHaveCount(0)
      await expect(panel(page).getByTestId('activity-comment').filter({ hasText: 'Verde' })).not.toHaveCount(0)
      await expect(simple).toHaveCount(0)

      await panel(page).getByTestId('inbox-panel-close').click()
      await double.getByTestId('inbox-item-open').click()
      const question = panel(page).getByTestId('item-question')
      await expect(question).toBeVisible()
      await panel(page).getByTestId('item-title').click()
      await page.keyboard.press('1')
      await expect(question).toContainText('Azul')
      const sentTwo = page.waitForRequest((r) => r.method() === 'POST' && /\/comments/.test(r.url()))
      await page.keyboard.press('1')
      await sentTwo
      await expect(question).toHaveCount(0)
      await expect(double).toHaveCount(0)
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })

  test('comentar no painel e "Abrir no bot" leva à página do item no bot', async ({ page, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Inbox Comentário')
    try {
      const item = await seed(page, baseURL, bot, { title: 'Comentar aqui', status: 'needs_you', question: { text: 'Posso mesclar?' } })
      await page.goto('/inbox?aba=todas')
      await rows(page, 'Bot Inbox Comentário').getByTestId('inbox-item-open').click()
      await expect(panel(page)).toBeVisible()
      await panel(page).getByRole('textbox').fill('Pode sim, tudo certo')
      await panel(page).getByTestId('comment-submit').click()
      await expect(panel(page).getByTestId('activity-comment').filter({ hasText: 'Pode sim, tudo certo' })).toHaveCount(1)

      await panel(page).getByTestId('inbox-open-in-bot').click()
      await expect(page).toHaveURL(new RegExp(`/bots/${bot.id}\\?item=${item.uid}`))
      await expect(page.getByTestId('item-view')).toBeVisible()
      await expect(page.getByTestId('item-title')).toContainText('Comentar aqui')
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })

  test('com os bots desligados não há linha de item; as linhas de sessão seguem', async ({ page, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Inbox Desligado')
    try {
      await seed(page, baseURL, bot, { title: 'Some quando desliga', status: 'needs_you', question: { text: 'Pergunta?' } })
      await page.goto('/inbox?aba=todas')
      await expect(rows(page, 'Bot Inbox Desligado')).toHaveCount(1)
      // As linhas de sessão semeadas continuam na Caixa.
      const sessions = page.getByTestId('conversation-row')

      await page.goto('/preferencias?aba=bots')
      await page.getByTestId('bots-enable').click()
      await expect(page.getByTestId('bots-list')).toHaveCount(0)
      await page.goto('/inbox?aba=todas')
      await expect(page.getByTestId('inbox-item-row')).toHaveCount(0)
      await expect(sessions.first()).toBeVisible()
      await expect(page.getByTestId('empty').or(page.getByTestId('date-group').first())).toBeVisible()
    } finally {
      await page.request.put('/api/bots/settings', { headers: headers(baseURL), data: { enabled: true } })
      await remove(page, baseURL, bot.id)
    }
  })

  test('as linhas de conversa da Caixa seguem na aba Todas', async ({ page }) => {
    await page.goto('/inbox?aba=todas')
    await expect(page.getByTestId('conversation-row').first()).toBeVisible()
    await expect(page.getByTestId('inbox-item-row')).toHaveCount(0)
  })

  test('no celular a Caixa não rola para o lado: só a faixa das abas rola', async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 })
    await page.goto('/inbox?aba=todas')
    await expect(page.getByTestId('conversation-row').first()).toBeVisible()
    await expect(page.getByRole('tab', { name: 'Todas' })).toBeInViewport()
    const wide = await page.evaluate(() => Array.from(document.querySelectorAll('html, main, .page-frame')).some((el) => el.scrollWidth > el.clientWidth))
    expect(wide).toBe(false)
  })
})

test.describe('layout do painel', () => {
  test('tela estreita: painel ocupa a largura, o comentário rola e o foco é visível', async ({ page, baseURL }) => {
    await page.setViewportSize({ width: 390, height: 700 })
    const bot = await createBot(page, baseURL, 'Bot Inbox Estreito')
    try {
      await seed(page, baseURL, bot, { title: 'Painel estreito', status: 'needs_you', question: { text: 'Posso mesclar?' } })
      await page.goto('/inbox?aba=todas')
      await rows(page, 'Bot Inbox Estreito').getByTestId('inbox-item-open').click()
      await expect(panel(page)).toBeVisible()
      const box = await panel(page).boundingBox()
      expect(box!.x).toBeGreaterThanOrEqual(-1)
      expect(Math.round(box!.width)).toBeLessThanOrEqual(390)
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)

      // O campo do comentário e o botão de enviar ficam alcançáveis dentro da altura do painel.
      const field = panel(page).getByRole('textbox')
      await field.scrollIntoViewIfNeeded()
      await expect(field).toBeVisible()
      await field.fill(Array.from({ length: 30 }, (_, i) => `linha ${i}`).join('\n'))
      const submit = panel(page).getByTestId('comment-submit')
      await submit.scrollIntoViewIfNeeded()
      const sub = await submit.boundingBox()
      expect(sub!.y + sub!.height).toBeLessThanOrEqual(700 + 1)

      // Foco visível no fechar.
      await page.keyboard.press('Escape') // sai do campo para o painel
      const close = panel(page).getByTestId('inbox-panel-close')
      await close.focus()
      await page.keyboard.press('Shift+Tab')
      await page.keyboard.press('Tab')
      await expect(close).toBeFocused()
      const outline = await close.evaluate((el) => getComputedStyle(el).outlineStyle)
      expect(outline).not.toBe('none')
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })
})
