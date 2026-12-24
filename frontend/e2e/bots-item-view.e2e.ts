import type { Page } from '@playwright/test'
import { createBot, remove, seed } from './bots-items-support'
import { expect, test } from './fixtures'

// A página do item do bot (`?item=<uid>`), a Atividade, os comentários e as perguntas com respostas rápidas (marco 49).
// Cada teste cria o próprio bot e o apaga no `finally`.

// 1x1 PNG.
const PNG = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==', 'base64')

const twoAsks = [
  { prompt: 'Qual cor?', options: [{ label: 'Azul' }, { label: 'Verde' }] },
  { prompt: 'Qual forma?', options: [{ label: 'Círculo' }, { label: 'Quadrado' }] },
]

const view = (page: Page) => page.getByTestId('item-view')
// A pergunta da página do item: a mesma aparece também num cartão no fim do chat, quando ele termina de carregar.
const questionOf = (page: Page) => view(page).getByTestId('item-question')
// Os comentários da pessoa (o do bot com a pergunta também lista as opções).
const mine = (page: Page, text: string) =>
  page.getByTestId('activity-comment').filter({ has: page.getByTestId('comment-who').filter({ hasText: 'Você' }) }).filter({ hasText: text })
const statusOf = (page: Page) => page.getByTestId('item-header').getByTestId('item-status')

test.describe('página do item', () => {
  test.use({ viewport: { width: 1500, height: 900 } })

  test('cabeçalho, descrição, campos e menu de status; Esc e o botão voltar fecham a página', async ({ page, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Item Página')
    try {
      const item = await seed(page, baseURL, bot, { title: 'Item completo', status: 'in_progress', description: 'Texto **em destaque**', done_means: 'tudo verde' })
      await page.goto(`/bots/${bot.id}?item=${item.uid}`)
      await expect(page.getByTestId('item-title')).toContainText('Item completo')
      await expect(page.getByTestId('item-title')).toContainText(`#${item.number}`)
      await expect(page.getByTestId('item-description').locator('strong')).toHaveText('em destaque')
      await expect(page.getByTestId('item-done-means')).toHaveText('tudo verde')
      await expect(page.getByTestId('item-chat')).toHaveText('Conversa principal')
      await expect(page.getByTestId('activity-line')).toContainText('adicionou este item')
      await expect(page.getByTestId('activity-no-comments')).toHaveText('Ainda sem comentários.')
      // Abrir o bot direto no item não vira lista: o quadro não aparece.
      await expect(page.getByTestId('bot-items-board')).toHaveCount(0)

      // Menu de status: Feito. O item fecha e a Atividade registra.
      await statusOf(page).click()
      await page.getByRole('menuitemradio', { name: 'Feito' }).click()
      await expect(statusOf(page)).toContainText('Feito')
      await expect(page.getByTestId('activity-line').filter({ hasText: 'feito' })).toHaveCount(1)
      // Reabre: Planejado.
      await statusOf(page).click()
      await page.getByRole('menuitemradio', { name: 'Planejado' }).click()
      await expect(statusOf(page)).toContainText('Planejado')

      // Esc, fora de campo, volta ao Início (tira o item da query).
      await page.getByTestId('item-title').click()
      await page.keyboard.press('Escape')
      await expect(page).not.toHaveURL(/item=/)
      await expect(page.getByTestId('bot-items-board')).toBeVisible()

      // O botão voltar faz o mesmo (o item voltou a Planejado, que começa dobrado).
      await page.locator('[data-test="items-group"][data-group="planned"]').getByTestId('group-toggle').click()
      await page.getByTestId('item-open').first().click()
      await expect(view(page)).toBeVisible()
      await page.getByTestId('item-back').click()
      await expect(page).not.toHaveURL(/item=/)
      await expect(page.getByTestId('bot-items-board')).toBeVisible()
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })

  test('mover para Aguardando pede a nota e mostra o cartão de espera', async ({ page, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Item Espera')
    try {
      const item = await seed(page, baseURL, bot, { title: 'Vai esperar', status: 'in_progress' })
      await page.goto(`/bots/${bot.id}?item=${item.uid}`)
      await statusOf(page).click()
      await page.getByRole('menuitemradio', { name: 'Aguardando…' }).click()
      const dialog = page.getByRole('dialog', { name: /O que .* está esperando\?/ })
      await dialog.getByTestId('wait-note').fill('a revisão do Caio')
      await dialog.getByRole('button', { name: 'Mover para Aguardando' }).click()
      await expect(statusOf(page)).toContainText('Aguardando')
      await expect(page.getByTestId('item-view')).toContainText('a revisão do Caio')
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })

  test('adiar com um clique e trazer de volta, na página do item', async ({ page, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Item Adiar')
    try {
      const item = await seed(page, baseURL, bot, { title: 'Adiar na página', status: 'in_progress' })
      await page.goto(`/bots/${bot.id}?item=${item.uid}`)
      await expect(page.getByTestId('item-snoozed')).toHaveCount(0)
      await page.getByTestId('snooze-choice').filter({ hasText: 'Amanhã' }).click()
      await expect(page.getByTestId('item-snoozed')).toContainText('Adiado até')
      await page.getByTestId('item-unsnooze').click()
      await expect(page.getByTestId('item-snoozed')).toHaveCount(0)
      await expect(page.getByTestId('activity-line').filter({ hasText: / adiou este item/ })).toHaveCount(1)
      await expect(page.getByTestId('activity-line').filter({ hasText: 'trouxe este item de volta' })).toHaveCount(1)
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })

  test('"Marcar como feito" fecha o item na hora, e "Desfazer" o devolve', async ({ page, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Item Desfazer')
    try {
      const item = await seed(page, baseURL, bot, { title: 'Concluir e voltar', status: 'in_progress' })
      await page.goto(`/bots/${bot.id}?item=${item.uid}`)
      await page.getByTestId('item-finish').click()
      await expect(statusOf(page)).toContainText('Feito')
      await expect(page.getByTestId('item-finish')).toHaveCount(0)
      await page.getByRole('button', { name: 'Desfazer', exact: true }).click()
      await expect(statusOf(page)).toContainText('Em andamento')
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })

  test('uma descrição com títulos abre por trechos', async ({ page, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Item Trechos')
    try {
      const item = await seed(page, baseURL, bot, { title: 'Descrição em trechos', status: 'in_progress', description: '## O pedido\n\nTrocar o banco.\n\n## Os passos\n\nPrimeiro o backup.' })
      await page.goto(`/bots/${bot.id}?item=${item.uid}`)
      const description = page.getByTestId('item-description')
      await expect(description.getByTestId('text-part')).toHaveCount(2)
      await expect(description.getByTestId('part-body')).toHaveCount(0)
      await description.getByRole('button', { name: /^Os passos/ }).click()
      await expect(description.getByTestId('part-body')).toContainText('Primeiro o backup.')
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })

  test('anterior e próximo andam pela lista e anunciam o item', async ({ page, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Item Passos')
    try {
      await seed(page, baseURL, bot, { title: 'Passo A', status: 'in_progress' })
      await seed(page, baseURL, bot, { title: 'Passo B', status: 'in_progress' })
      await seed(page, baseURL, bot, { title: 'Passo C', status: 'in_progress' })
      await page.goto(`/bots/${bot.id}`)
      // Abre o primeiro da lista.
      await page.getByTestId('item-open').first().click()
      const place = page.getByTestId('item-place')
      await expect(place).toHaveText('1 de 3')
      const first = await page.getByTestId('item-title').innerText()
      await expect(page.getByRole('button', { name: 'Item anterior' })).toHaveAttribute('aria-disabled', 'true')

      await page.getByRole('button', { name: 'Próximo item' }).click()
      await expect(place).toHaveText('2 de 3')
      await expect(page.getByTestId('item-live')).toContainText(/Item 2 de 3: /)
      expect(await page.getByTestId('item-title').innerText()).not.toBe(first)
      await page.getByRole('button', { name: 'Próximo item' }).click()
      await expect(place).toHaveText('3 de 3')
      await expect(page.getByRole('button', { name: 'Próximo item' })).toHaveAttribute('aria-disabled', 'true')
      await page.getByRole('button', { name: 'Item anterior' }).click()
      await expect(place).toHaveText('2 de 3')
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })

  test('comentar com Enter, Shift+Enter quebra a linha, e a imagem anexada aparece na Atividade', async ({ page, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Item Comentário')
    try {
      const item = await seed(page, baseURL, bot, { title: 'Comentável', status: 'in_progress' })
      await page.goto(`/bots/${bot.id}?item=${item.uid}`)
      const box = page.getByRole('textbox', { name: 'Comentário' })
      const submit = page.getByTestId('comment-submit')
      await expect(submit).toBeDisabled()

      await box.fill('Primeiro')
      await box.press('Shift+Enter')
      await box.pressSequentially('segunda linha')
      await expect(box).toHaveValue('Primeiro\nsegunda linha')
      await box.press('Enter')
      const first = page.getByTestId('activity-comment').filter({ hasText: 'segunda linha' })
      await expect(first).toHaveCount(1)
      await expect(first.getByTestId('comment-who')).toHaveText('Você')
      await expect(box).toHaveValue('')
      await expect(page.getByTestId('activity-no-comments')).toHaveCount(0)

      // Imagem anexada, sem texto: o botão liga e o comentário leva a imagem, que a Atividade carrega.
      await page.locator('input[type="file"]').setInputFiles({ name: 'foto.png', mimeType: 'image/png', buffer: PNG })
      await expect(page.getByTestId('comment-draft-image')).toContainText('foto.png')
      await box.fill('com imagem')
      await submit.click()
      const withImage = page.getByTestId('activity-comment').filter({ hasText: 'com imagem' })
      await expect(withImage).toHaveCount(1)
      await expect(withImage.getByTestId('comment-image')).toBeVisible()
      await expect(withImage.getByTestId('comment-image').locator('img')).toBeVisible()
      await expect.poll(() => withImage.getByTestId('comment-image').locator('img').evaluate((img: HTMLImageElement) => img.complete && img.naturalWidth)).toBeGreaterThan(0)
      await expect(page.getByTestId('comment-draft-image')).toHaveCount(0)
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })

  test('uma imagem colada entra no rascunho do comentário', async ({ page, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Item Colar')
    try {
      const item = await seed(page, baseURL, bot, { title: 'Colar imagem', status: 'in_progress' })
      await page.goto(`/bots/${bot.id}?item=${item.uid}`)
      const box = page.getByRole('textbox', { name: 'Comentário' })
      await box.focus()
      await box.evaluate((el, base64) => {
        const bytes = Uint8Array.from(atob(base64), (c) => c.charCodeAt(0))
        const data = new DataTransfer()
        data.items.add(new File([bytes], 'colada.png', { type: 'image/png' }))
        el.dispatchEvent(new ClipboardEvent('paste', { clipboardData: data, bubbles: true, cancelable: true }))
      }, PNG.toString('base64'))
      await expect(page.getByTestId('comment-draft-image')).toHaveCount(1)
      await page.getByTestId('comment-submit').click()
      await expect(page.getByTestId('activity-comment').getByTestId('comment-image')).toBeVisible()
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })

  test('mais de 20 imagens são recusadas antes de enviar, e o texto e as que cabem ficam', async ({ page, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Item Limite')
    try {
      const item = await seed(page, baseURL, bot, { title: 'Limite de imagens', status: 'in_progress' })
      await page.goto(`/bots/${bot.id}?item=${item.uid}`)
      const box = page.getByRole('textbox', { name: 'Comentário' })
      await box.fill('Texto que fica')
      const files = Array.from({ length: 21 }, (_, i) => ({ name: `img${i}.png`, mimeType: 'image/png', buffer: PNG }))
      await page.locator('input[type="file"]').setInputFiles(files)
      await expect(page.getByTestId('comment-problem')).toBeVisible()
      await expect(page.getByTestId('comment-draft-image')).toHaveCount(20)
      await expect(box).toHaveValue('Texto que fica')
      await expect(page.getByTestId('activity-comment')).toHaveCount(0)
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })

  test('link velho: item que não existe mostra "Este item foi apagado." sem erro da aplicação no console', async ({ page, baseURL, consoleErrors }) => {
    const bot = await createBot(page, baseURL, 'Bot Item Apagado')
    try {
      await page.goto(`/bots/${bot.id}?item=00000000-0000-4000-8000-000000000000`)
      await expect(page.getByTestId('item-deleted')).toHaveText('Este item foi apagado.')
      // O navegador registra o 404 sozinho ("Failed to load resource"); é a única mensagem que passa.
      expect(consoleErrors.filter((m) => !/Failed to load resource.*404/.test(m))).toEqual([])
      consoleErrors.length = 0
      // Voltar leva ao quadro.
      await page.getByTestId('item-back').click()
      await expect(page).not.toHaveURL(/item=/)
      await expect(page.getByTestId('bot-items-board')).toBeVisible()
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })

  test('link para o item de outro bot leva ao bot dono', async ({ page, baseURL }) => {
    const a = await createBot(page, baseURL, 'Bot Item Dono')
    const b = await createBot(page, baseURL, 'Bot Item Outro')
    try {
      const item = await seed(page, baseURL, a, { title: 'Do dono', status: 'in_progress' })
      await page.goto(`/bots/${b.id}?item=${item.uid}`)
      await expect(page).toHaveURL(new RegExp(`/bots/${a.id}\\?item=${item.uid}$`))
      await expect(page.getByTestId('item-title')).toContainText('Do dono')
    } finally {
      await remove(page, baseURL, a.id, b.id)
    }
  })

  test('o chip #N de uma nota do chat do bot abre a página do item', async ({ page, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Item Chip')
    try {
      const item = await seed(page, baseURL, bot, { title: 'Chip no chat', status: 'in_progress' })
      await page.goto(`/bots/${bot.id}`)
      const chip = page.getByTestId('item-chip').filter({ hasText: `#${item.number}` }).first()
      await expect(chip).toBeVisible()
      await chip.click()
      await expect(page).toHaveURL(new RegExp(`/bots/${bot.id}\\?item=${item.uid}$`))
      await expect(page.getByTestId('item-title')).toContainText('Chip no chat')
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })

  test('o rodapé do comentário fica fixo e a Atividade rola por cima', async ({ page, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Item Rodapé')
    try {
      const long = Array.from({ length: 30 }, (_, i) => `Parágrafo ${i + 1} da descrição longa.`).join('\n\n')
      const item = await seed(page, baseURL, bot, { title: 'Descrição longa', status: 'in_progress', description: long })
      await page.goto(`/bots/${bot.id}?item=${item.uid}`)
      const box = page.getByTestId('comment-box')
      await expect(box).toBeInViewport()
      const before = await box.boundingBox()
      // A descrição começa recolhida e "Mostrar mais" a abre.
      await page.getByTestId('item-description-toggle').click()
      await expect(page.getByTestId('item-description-toggle')).toHaveText('Mostrar menos')
      await page.getByTestId('activity-no-comments').scrollIntoViewIfNeeded()
      const after = await box.boundingBox()
      expect(after!.y).toBeCloseTo(before!.y, 0)
      await expect(box).toBeInViewport()
      // Sem rolagem horizontal da página.
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true)
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })

  test('foco visível no botão voltar e nas linhas do quadro', async ({ page, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Item Foco')
    try {
      const item = await seed(page, baseURL, bot, { title: 'Foco', status: 'in_progress' })
      await page.goto(`/bots/${bot.id}`)
      const open = page.getByTestId('item-open').first()
      await open.focus()
      await page.keyboard.press('Shift+Tab')
      await page.keyboard.press('Tab')
      await expect(open).toBeFocused()
      expect(await open.evaluate((el) => getComputedStyle(el).outlineStyle)).not.toBe('none')
      await page.goto(`/bots/${bot.id}?item=${item.uid}`)
      const back = page.getByTestId('item-back')
      await back.focus()
      await page.keyboard.press('Shift+Tab')
      await page.keyboard.press('Tab')
      await expect(back).toBeFocused()
      expect(await back.evaluate((el) => getComputedStyle(el).outlineStyle)).not.toBe('none')
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })
})

test.describe('janela estreita', () => {
  test.use({ viewport: { width: 1000, height: 800 } })

  test('na gaveta, ?item= abre o painel no item e sem rolagem horizontal', async ({ page, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Item Gaveta')
    try {
      const item = await seed(page, baseURL, bot, { title: 'Na gaveta', status: 'in_progress', description: 'Uma descrição qualquer' })
      await page.goto(`/bots/${bot.id}?item=${item.uid}`)
      await expect(view(page)).toBeVisible()
      await expect(page.getByTestId('item-title')).toContainText('Na gaveta')
      await expect(page.getByTestId('comment-box')).toBeInViewport()
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true)
      await page.getByTestId('item-back').click()
      await expect(page).not.toHaveURL(/item=/)
      await expect(page.getByTestId('bot-items-board')).toBeVisible()
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })

  test('na gaveta, a tecla 1 com o foco na pergunta envia a resposta (M2)', async ({ page, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Item Gaveta Tecla')
    try {
      const item = await seed(page, baseURL, bot, { title: 'Tecla na gaveta', status: 'needs_you', question: { text: 'Qual cor?', ask: { prompt: 'Qual cor?', options: [{ label: 'Azul' }, { label: 'Verde' }] } } })
      await page.goto(`/bots/${bot.id}?item=${item.uid}`)
      const drawer = page.getByTestId('bot-drawer')
      await expect(drawer).toBeVisible()
      const question = drawer.getByTestId('item-question')
      await expect(question).toBeVisible()
      await drawer.getByTestId('item-title').click()
      const sent = page.waitForRequest((r) => r.method() === 'POST' && /\/comments/.test(r.url()))
      await page.keyboard.press('1')
      await sent
      await expect(question).toHaveCount(0)
      await expect(drawer.getByTestId('activity-comment').filter({ hasText: 'Azul' })).not.toHaveCount(0)
      await expect(drawer).toBeVisible()
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })

  test('na gaveta, duas decisões respondidas só com a tecla 1 e 1 enviam a resposta (M2)', async ({ page, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Item Gaveta Duas')
    try {
      const item = await seed(page, baseURL, bot, { title: 'Duas na gaveta', status: 'needs_you', question: { text: 'Duas decisões', asks: twoAsks } })
      await page.goto(`/bots/${bot.id}?item=${item.uid}`)
      const drawer = page.getByTestId('bot-drawer')
      const question = drawer.getByTestId('item-question')
      await expect(question).toBeVisible()
      await drawer.getByTestId('item-title').click()
      await page.keyboard.press('1')
      await expect(question).toContainText('Azul')
      const sent = page.waitForRequest((r) => r.method() === 'POST' && /\/comments/.test(r.url()))
      await page.keyboard.press('1')
      await sent
      await expect(question).toHaveCount(0)
      const comment = drawer.getByTestId('activity-comment').filter({ has: page.getByTestId('comment-who').filter({ hasText: 'Você' }) })
      await expect(comment.filter({ hasText: 'Azul' })).toHaveCount(1)
      await expect(comment.filter({ hasText: 'Círculo' })).toHaveCount(1)
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })
})

test.describe('perguntas com respostas rápidas', () => {
  test.use({ viewport: { width: 1500, height: 900 } })

  const ask = (prompt: string) => ({
    prompt,
    options: [{ label: 'Azul' }, { label: 'Verde', detail: 'mais viva' }],
    recommended: 1,
  })

  test('a tecla 1 escolhe a primeira opção, e o item sai de Espera você', async ({ page, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Item Pergunta')
    try {
      const item = await seed(page, baseURL, bot, { title: 'Escolher cor', status: 'needs_you', question: { text: 'Qual cor?', ask: ask('Qual cor?') } })
      await page.goto(`/bots/${bot.id}`)
      await expect(page.locator('[data-test="items-group"][data-group="needs_you"]').getByTestId('item-row')).toHaveCount(1)
      await page.getByTestId('item-open').first().click()
      const question = questionOf(page)
      await expect(question).toBeVisible()
      // A recomendada vem primeiro, com a marca.
      const options = question.getByTestId('ask-option')
      await expect(options.first()).toContainText('Verde')
      await expect(options.first()).toContainText('Recomendada')
      await expect(options.nth(1)).toContainText('Azul')

      // A tecla 1 (fora de campo) escolhe a primeira linha.
      await page.getByTestId('item-title').click()
      await page.keyboard.press('1')
      await expect(question).toHaveCount(0)
      // A resposta vira um comentário na Atividade, com o rótulo escolhido.
      await expect(mine(page, 'Verde')).toHaveCount(1)
      await expect(statusOf(page)).not.toContainText('Espera você')

      await page.getByTestId('item-back').click()
      await expect(page.locator('[data-test="items-group"][data-group="needs_you"]')).toHaveCount(0)
      expect(item.uid).toBeTruthy()
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })

  test('"Outra…" abre o campo e envia a resposta digitada', async ({ page, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Item Outra')
    try {
      const item = await seed(page, baseURL, bot, { title: 'Escolher forma', status: 'needs_you', question: { text: 'Qual forma?', ask: ask('Qual forma?') } })
      await page.goto(`/bots/${bot.id}?item=${item.uid}`)
      const question = questionOf(page)
      await question.getByTestId('ask-other-row').click()
      const field = question.getByTestId('ask-other-input')
      await expect(field).toBeFocused()
      await field.fill('Triangular')
      await question.getByRole('button', { name: 'Enviar resposta' }).click()
      await expect(question).toHaveCount(0)
      await expect(page.getByTestId('activity-comment').filter({ hasText: 'Triangular' })).toHaveCount(1)
      await expect(statusOf(page)).not.toContainText('Espera você')
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })

  test('a tecla depois do número de opções vai a "Outra…"', async ({ page, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Item Tecla Outra')
    try {
      const item = await seed(page, baseURL, bot, { title: 'Tecla outra', status: 'needs_you', question: { text: 'Qual?', ask: ask('Qual?') } })
      await page.goto(`/bots/${bot.id}?item=${item.uid}`)
      await page.getByTestId('item-title').click()
      await page.keyboard.press('3')
      await expect(questionOf(page).getByTestId('ask-other-input')).toBeFocused()
      // Enter no campo vazio escolhe a recomendada.
      await page.keyboard.press('Enter')
      await expect(questionOf(page)).toHaveCount(0)
      await expect(mine(page, 'Verde')).toHaveCount(1)
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })

  test('pergunta só com texto mostra "Sua resposta…", que leva à caixa de comentário', async ({ page, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Item Texto')
    try {
      const item = await seed(page, baseURL, bot, { title: 'Só texto', status: 'needs_you', question: { text: 'Posso mesclar?' } })
      await page.goto(`/bots/${bot.id}?item=${item.uid}`)
      const question = questionOf(page)
      await expect(question).toContainText('Posso mesclar?')
      await question.getByTestId('ask-your-answer').click()
      await expect(page.getByRole('textbox', { name: 'Comentário' })).toBeFocused()
      await page.keyboard.type('Pode')
      await page.keyboard.press('Enter')
      await expect(page.getByTestId('activity-comment').filter({ hasText: 'Pode' })).toHaveCount(1)
      await expect(statusOf(page)).not.toContainText('Espera você')
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })
  test('enviar só a primeira de duas decisões leva a segunda em skipped, e o item sai de Espera você (M3)', async ({ page, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Item Parcial')
    try {
      const item = await seed(page, baseURL, bot, { title: 'Envio parcial', status: 'needs_you', question: { text: 'Duas decisões', asks: twoAsks } })
      await page.goto(`/bots/${bot.id}?item=${item.uid}`)
      const question = questionOf(page)
      await expect(question).toBeVisible()
      await page.getByTestId('item-title').click()
      await page.keyboard.press('1')
      await expect(question).toContainText('Azul')
      const sent = page.waitForRequest((r) => r.method() === 'POST' && /\/comments/.test(r.url()))
      await question.getByRole('button', { name: /^Enviar/ }).click()
      const body = (await sent).postDataJSON() as { skipped?: string[] }
      expect(body.skipped ?? []).toHaveLength(1)
      expect(JSON.stringify(body.skipped)).toContain('forma')
      await expect(question).toHaveCount(0)
      await expect(statusOf(page)).not.toContainText('Espera você')
      await page.getByTestId('item-back').click()
      await expect(page.locator('[data-test="items-group"][data-group="needs_you"]')).toHaveCount(0)
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })
})
