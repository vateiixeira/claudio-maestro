import type { Locator, Page } from '@playwright/test'
import { createBot, headers, remove, seed } from './bots-items-support'
import { expect, test } from './fixtures'

// Itens dos bots (marco 49): o quadro no Início. A página do item e as perguntas estão em `bots-item-view.e2e.ts`. Cada teste cria o próprio bot, semeia os
// itens pela rota de teste `POST /api/e2e/bot-items` (montada só no servidor de E2E) e apaga o bot no `finally`.

const group = (page: Page, id: string): Locator => page.locator(`[data-test="items-group"][data-group="${id}"]`)
const rows = (scope: Locator): Locator => scope.getByTestId('item-row')
const rowOf = (page: Page, title: string): Locator => page.getByTestId('item-row').filter({ hasText: title })

/** Abre o grupo se estiver dobrado. */
async function unfold(scope: Locator) {
  const toggle = scope.getByTestId('group-toggle')
  if ((await toggle.getAttribute('aria-expanded')) === 'false') await toggle.click()
  await expect(toggle).toHaveAttribute('aria-expanded', 'true')
}

test.describe('quadro de itens no Início do bot', () => {
  test.use({ viewport: { width: 1500, height: 900 } })

  test('grupos, dobra padrão, "Mostrar mais" e clique que abre o item', async ({ page, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Itens Quadro')
    try {
      for (let i = 1; i <= 7; i++) await seed(page, baseURL, bot, { title: `Planejado ${i}` })
      const working = await seed(page, baseURL, bot, { title: 'Em curso', status: 'in_progress', description: 'Descrição **forte**', done_means: 'tudo certo' })
      await seed(page, baseURL, bot, { title: 'Espera algo', status: 'waiting', wait: 'o deploy' })
      await seed(page, baseURL, bot, { title: 'Decidir agora', status: 'needs_you', question: { text: 'Qual cor?', ask: { prompt: 'Qual cor?', options: [{ label: 'Azul' }, { label: 'Verde' }] } } })

      await page.goto(`/bots/${bot.id}`)
      const board = page.getByTestId('bot-items-board')
      // Abertos por padrão: Espera você, Em andamento e Aguardando; Planejado começa dobrado.
      for (const id of ['needs_you', 'working', 'waiting']) await expect(group(page, id).getByTestId('group-toggle')).toHaveAttribute('aria-expanded', 'true')
      await expect(group(page, 'planned').getByTestId('group-toggle')).toHaveAttribute('aria-expanded', 'false')
      await expect(group(page, 'planned').getByTestId('group-count')).toContainText('7')
      await expect(rows(group(page, 'planned'))).toHaveCount(0)
      await expect(rowOf(page, 'Decidir agora')).toBeVisible()
      await expect(board.getByTestId('items-all-clear')).toHaveCount(0)

      // Desdobrar mostra cinco linhas e "Mostrar mais 2".
      await group(page, 'planned').getByTestId('group-toggle').click()
      await expect(rows(group(page, 'planned'))).toHaveCount(5)
      await group(page, 'planned').getByTestId('group-more').click()
      await expect(rows(group(page, 'planned'))).toHaveCount(7)
      await expect(group(page, 'planned').getByTestId('group-more')).toHaveCount(0)

      // A dobra fica guardada por bot: sobrevive à recarga.
      await page.reload()
      await expect(group(page, 'planned').getByTestId('group-toggle')).toHaveAttribute('aria-expanded', 'true')

      // Clique na linha abre a página do item na mesma rota.
      await rowOf(page, 'Em curso').getByTestId('item-open').click()
      await expect(page).toHaveURL(new RegExp(`/bots/${bot.id}\\?item=${working.uid}$`))
      await expect(page.getByTestId('item-title')).toContainText('Em curso')
      await expect(page.getByTestId('item-view')).toBeVisible()
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })

  test('seleção com shift, "Mover para" Aguardando com a nota e Esc que limpa', async ({ page, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Itens Seleção')
    try {
      for (let i = 1; i <= 4; i++) await seed(page, baseURL, bot, { title: `Item sel ${i}` })
      await page.goto(`/bots/${bot.id}`)
      await unfold(group(page, 'planned'))

      const planned = group(page, 'planned')
      // O mais novo vem primeiro. Marca a primeira linha e, com shift, a terceira: três selecionados.
      const first = rows(planned).nth(0)
      const third = rows(planned).nth(2)
      await first.hover()
      await first.getByTestId('item-select').click()
      await expect(page.getByTestId('selection-count')).toHaveText('1 selecionado')
      await third.hover()
      await third.getByTestId('item-select').click({ modifiers: ['Shift'] })
      await expect(page.getByTestId('selection-count')).toHaveText('3 selecionados')
      await expect(planned.getByRole('checkbox', { checked: true })).toHaveCount(3)

      // Esc limpa a seleção.
      await page.keyboard.press('Escape')
      await expect(page.getByTestId('selection-pill')).toHaveCount(0)

      // De novo, e agora move para Aguardando: pede a nota.
      await first.hover()
      await first.getByTestId('item-select').click()
      await third.hover()
      await third.getByTestId('item-select').click({ modifiers: ['Shift'] })
      await page.getByTestId('selection-move').click()
      await page.getByRole('menuitemradio', { name: 'Aguardando…' }).click()
      const dialog = page.getByRole('dialog', { name: 'O que 3 itens estão esperando?' })
      await expect(dialog).toBeVisible()
      await expect(dialog.getByTestId('wait-note')).toBeFocused()
      // Sem nota o botão fica desligado.
      await expect(dialog.getByRole('button', { name: 'Mover para Aguardando' })).toBeDisabled()
      await dialog.getByTestId('wait-note').fill('a revisão')
      await dialog.getByRole('button', { name: 'Mover para Aguardando' }).click()
      await expect(dialog).toHaveCount(0)

      await expect(rows(group(page, 'waiting'))).toHaveCount(3)
      await expect(rows(group(page, 'planned'))).toHaveCount(1)
      await expect(page.getByTestId('selection-pill')).toHaveCount(0)
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })

  test('adiar para amanhã tira o item da lista e leva a Adiados; trazer de volta devolve', async ({ page, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Itens Adiar')
    try {
      await seed(page, baseURL, bot, { title: 'Adiável', status: 'in_progress' })
      await seed(page, baseURL, bot, { title: 'Fica por aqui', status: 'in_progress' })
      await page.goto(`/bots/${bot.id}`)
      await expect(rows(group(page, 'working'))).toHaveCount(2)

      const row = rowOf(page, 'Adiável')
      await row.hover()
      await row.getByTestId('item-snooze').click()
      await page.getByRole('menuitem', { name: /^Amanhã/ }).click()

      await expect(rows(group(page, 'working'))).toHaveCount(1)
      const snoozed = group(page, 'snoozed')
      await expect(snoozed.getByTestId('group-toggle')).toHaveAttribute('aria-expanded', 'false')
      await snoozed.getByTestId('group-toggle').click()
      const snoozedRow = rowOf(page, 'Adiável')
      await expect(snoozedRow).toBeVisible()
      await expect(snoozedRow.getByTestId('item-age')).toContainText(/^até /)

      await snoozedRow.hover()
      await snoozedRow.getByTestId('item-snooze').click()
      await page.getByRole('menuitem', { name: 'Trazer de volta' }).click()
      await expect(group(page, 'snoozed')).toHaveCount(0)
      await expect(rows(group(page, 'working'))).toHaveCount(2)
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })

  test('filtro "Só o que espera você", chip que remove e vazio filtrado', async ({ page, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Itens Filtro')
    try {
      await seed(page, baseURL, bot, { title: 'Só andando', status: 'in_progress' })
      await seed(page, baseURL, bot, { title: 'Preciso de você', status: 'needs_you', question: { text: 'Posso?' } })
      await page.goto(`/bots/${bot.id}`)
      await expect(rowOf(page, 'Só andando')).toBeVisible()

      await page.getByRole('button', { name: 'Filtrar itens' }).click()
      await page.getByRole('menuitemcheckbox', { name: 'Só o que espera você' }).click()
      await page.keyboard.press('Escape')
      await expect(rowOf(page, 'Só andando')).toHaveCount(0)
      await expect(rowOf(page, 'Preciso de você')).toBeVisible()
      await expect(page.getByTestId('filter-chip')).toContainText('Espera você')

      // O filtro fica no endereço: recarregar o mantém.
      await expect(page).toHaveURL(/[?&]itens=espera/)
      await page.reload()
      await expect(rowOf(page, 'Preciso de você')).toBeVisible()
      await expect(rowOf(page, 'Só andando')).toHaveCount(0)

      // Tirar o chip desfaz o filtro.
      await page.getByRole('button', { name: 'Remover o filtro Espera você' }).click()
      await expect(rowOf(page, 'Só andando')).toBeVisible()

      // Filtro por chat: sem itens do chat escolhido... a conversa principal tem todos, então fica o conjunto inteiro.
      await page.getByRole('button', { name: 'Filtrar itens' }).click()
      await page.getByRole('menuitemcheckbox', { name: 'Conversa principal' }).click()
      await page.keyboard.press('Escape')
      await expect(page.getByTestId('filter-chip')).toContainText('Conversa principal')
      await expect(rowOf(page, 'Só andando')).toBeVisible()
      await page.getByRole('button', { name: 'Limpar filtros' }).click()
      await expect(page.getByTestId('filter-chip')).toHaveCount(0)
      await expect(page).not.toHaveURL(/conversas=/)
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })

  test('com o filtro ligado e nada que combine, mostra o vazio com o botão de limpar', async ({ page, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Itens Vazio')
    try {
      await seed(page, baseURL, bot, { title: 'Só andando', status: 'in_progress' })
      await page.goto(`/bots/${bot.id}`)
      await expect(rowOf(page, 'Só andando')).toBeVisible()
      await page.getByRole('button', { name: 'Filtrar itens' }).click()
      await page.getByRole('menuitemcheckbox', { name: 'Só o que espera você' }).click()
      await page.keyboard.press('Escape')
      await expect(page.getByTestId('items-empty-filtered')).toContainText('Nenhum item espera você.')
      await page.getByTestId('items-empty-filtered').getByTestId('filter-clear').click()
      await expect(rowOf(page, 'Só andando')).toBeVisible()
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })

  test('bot sem itens mostra o vazio, e "Tudo em dia" não aparece com item em andamento', async ({ page, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Itens Em Dia')
    try {
      await page.goto(`/bots/${bot.id}`)
      await expect(page.getByTestId('items-empty')).toContainText('Nenhum item ainda')
      await seed(page, baseURL, bot, { title: 'Em curso', status: 'in_progress' })
      await expect(rowOf(page, 'Em curso')).toBeVisible()
      await expect(page.getByTestId('items-all-clear')).toHaveCount(0)
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })

  test('setas andam entre as linhas e Enter abre o item', async ({ page, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Itens Teclado')
    try {
      const a = await seed(page, baseURL, bot, { title: 'Teclado A', status: 'in_progress' })
      const b = await seed(page, baseURL, bot, { title: 'Teclado B', status: 'in_progress' })
      await page.goto(`/bots/${bot.id}`)
      const open = page.getByTestId('item-open')
      await open.first().focus()
      await expect(open.first()).toBeFocused()
      await page.keyboard.press('ArrowDown')
      await expect(open.nth(1)).toBeFocused()
      await page.keyboard.press('Enter')
      // O segundo da lista é o mais antigo (a lista vai do mais novo ao mais antigo).
      await expect(page).toHaveURL(new RegExp(`\\?item=(${a.uid}|${b.uid})$`))
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })
})

// O percurso do marco 49: ver os itens, responder uma pergunta de duas decisões, comentar, adiar, mover e resolver pela Inbox.
const PNG = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==', 'base64')

test.describe('percurso do marco: itens dos bots e Inbox', () => {
  test.use({ viewport: { width: 1500, height: 900 } })

  test('ver, responder duas decisões, comentar, adiar, mover e responder pela Inbox', async ({ page, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Percurso Marco')
    try {
      const needs = await seed(page, baseURL, bot, {
        title: 'Escolher visual',
        status: 'needs_you',
        question: {
          text: 'Duas decisões',
          asks: [
            { prompt: 'Qual cor?', options: [{ label: 'Azul' }, { label: 'Verde' }] },
            { prompt: 'Qual forma?', options: [{ label: 'Círculo' }, { label: 'Quadrado' }] },
          ],
        },
      })
      await seed(page, baseURL, bot, { title: 'Item em curso', status: 'in_progress' })
      await seed(page, baseURL, bot, { title: 'Item planejado' })

      // Abrir o bot e ver os grupos.
      await page.goto(`/bots/${bot.id}`)
      await expect(rows(group(page, 'needs_you'))).toHaveCount(1)
      await expect(rows(group(page, 'working'))).toHaveCount(1)
      await expect(group(page, 'planned').getByTestId('group-count')).toContainText('1')

      // Abrir o item Needs you pela linha.
      await rowOf(page, 'Escolher visual').getByTestId('item-open').click()
      await expect(page).toHaveURL(new RegExp(`\\?item=${needs.uid}$`))
      const question = page.getByTestId('item-question')
      await expect(question).toBeVisible()

      // Primeira decisão pela tecla 1, segunda por "Outra…".
      await page.getByTestId('item-title').click()
      await page.keyboard.press('1')
      await expect(question).toContainText('Azul')
      await expect(question.getByTestId('ask-option').first()).toContainText('Círculo')
      // A decisão respondida sai de cena antes de a próxima aceitar o clique.
      await expect(question.getByTestId('ask-other-row')).toHaveCount(1)
      await question.getByTestId('ask-other-row').click()
      const other = question.getByTestId('ask-other-input')
      await expect(other).toBeFocused()
      await other.fill('Triângulo')
      await other.press('Enter')

      // O item sai de Espera você.
      await expect(question).toHaveCount(0)
      const mineComment = page.getByTestId('activity-comment').filter({ has: page.getByTestId('comment-who').filter({ hasText: 'Você' }) })
      await expect(mineComment.filter({ hasText: 'Triângulo' })).toHaveCount(1)
      await expect(mineComment.filter({ hasText: 'Azul' })).toHaveCount(1)
      await expect(page.getByTestId('item-header').getByTestId('item-status')).not.toContainText('Espera você')

      // Comentar com uma imagem e vê-la na Atividade.
      await page.locator('input[type="file"]').setInputFiles({ name: 'foto.png', mimeType: 'image/png', buffer: PNG })
      await expect(page.getByTestId('comment-draft-image')).toContainText('foto.png')
      await page.getByRole('textbox', { name: 'Comentário' }).fill('Segue a imagem')
      await page.getByTestId('comment-submit').click()
      const withImage = page.getByTestId('activity-comment').filter({ hasText: 'Segue a imagem' })
      await expect(withImage).toHaveCount(1)
      await expect(withImage.getByTestId('comment-image').locator('img')).toBeVisible()

      // Voltar ao quadro: o item não está mais em Espera você.
      await page.getByTestId('item-back').click()
      await expect(group(page, 'needs_you')).toHaveCount(0)

      // Adiar o planejado para amanhã e vê-lo em Adiados.
      await unfold(group(page, 'planned'))
      const planned = rowOf(page, 'Item planejado')
      // O botão só aparece com o ponteiro na linha, e uma releitura do quadro pode tirá-la de baixo dele.
      await expect(async () => {
        await planned.hover()
        await planned.getByTestId('item-snooze').click({ timeout: 1000 })
      }).toPass()
      await page.getByRole('menuitem', { name: /^Amanhã/ }).click()
      await expect(group(page, 'planned')).toHaveCount(0)
      await unfold(group(page, 'snoozed'))
      await expect(rows(group(page, 'snoozed')).filter({ hasText: 'Item planejado' })).toHaveCount(1)

      // Selecionar dois e mover para Aguardando com a nota.
      const working = rows(group(page, 'working'))
      await expect(working).toHaveCount(2)
      for (const index of [0, 1]) {
        await working.nth(index).hover()
        await working.nth(index).getByTestId('item-select').click()
      }
      await expect(page.getByTestId('selection-count')).toHaveText('2 selecionados')
      await page.getByTestId('selection-move').click()
      await page.getByRole('menuitemradio', { name: 'Aguardando…' }).click()
      const dialog = page.getByRole('dialog', { name: 'O que 2 itens estão esperando?' })
      await dialog.getByTestId('wait-note').fill('a revisão')
      await dialog.getByRole('button', { name: 'Mover para Aguardando' }).click()
      await expect(dialog).toHaveCount(0)
      await expect(rows(group(page, 'waiting'))).toHaveCount(2)
      await expect(group(page, 'working')).toHaveCount(0)

      // Outro Needs you aparece na Inbox e é respondido pelo painel.
      const second = await seed(page, baseURL, bot, {
        title: 'Escolher forma final',
        status: 'needs_you',
        question: { text: 'Qual forma?', ask: { prompt: 'Qual forma?', options: [{ label: 'Alta' }, { label: 'Baixa' }] } },
      })
      await page.goto('/inbox?aba=pede-voce')
      const inboxRow = page.getByTestId('inbox-item-row').filter({ hasText: 'Bot Percurso Marco' })
      await expect(inboxRow).toHaveCount(1)
      await inboxRow.getByTestId('inbox-item-open').click()
      const panel = page.getByTestId('inbox-item-panel')
      await expect(panel).toBeVisible()
      await panel.getByTestId('item-question').getByTestId('ask-option').first().click()
      await expect(panel.getByTestId('item-question')).toHaveCount(0)
      await expect(inboxRow).toHaveCount(0)

      // "Abrir no bot" leva à página do item.
      await panel.getByTestId('inbox-open-in-bot').click()
      await expect(page).toHaveURL(new RegExp(`/bots/${bot.id}\\?item=${second.uid}`))
      await expect(page.getByTestId('item-title')).toContainText('Escolher forma final')
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })
})

test.describe('quadro na gaveta (janela estreita)', () => {
  test.use({ viewport: { width: 1000, height: 800 } })

  test('com itens selecionados, Esc limpa a seleção e não fecha a gaveta; sem seleção, Esc fecha (m3)', async ({ page, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Itens Gaveta Esc')
    try {
      for (let i = 1; i <= 3; i++) await seed(page, baseURL, bot, { title: `Gaveta sel ${i}` })
      const first = await seed(page, baseURL, bot, { title: 'Gaveta abre', status: 'in_progress' })
      // ?item= abre a gaveta; o botão voltar mostra o quadro dentro dela.
      await page.goto(`/bots/${bot.id}?item=${first.uid}`)
      const drawer = page.getByTestId('bot-drawer')
      await expect(drawer).toBeVisible()
      await drawer.getByTestId('item-back').click()
      await expect(drawer.getByTestId('bot-items-board')).toBeVisible()
      const planned = drawer.locator('[data-test="items-group"][data-group="planned"]')
      await unfold(planned)
      for (const index of [0, 1]) {
        const row = rows(planned).nth(index)
        await row.hover()
        await row.getByTestId('item-select').click()
      }
      await expect(page.getByTestId('selection-count')).toHaveText('2 selecionados')

      await page.keyboard.press('Escape')
      await expect(page.getByTestId('selection-pill')).toHaveCount(0)
      await expect(drawer).toBeVisible()

      // Sem seleção, o Esc segue para a gaveta e a fecha.
      await page.keyboard.press('Escape')
      await expect(drawer).toHaveCount(0)
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })
})

for (const size of [{ width: 1440, height: 900 }, { width: 390, height: 844 }]) {
  test.describe(`itens parados em ${size.width} px`, () => {
    test.use({ viewport: size })

    test('"Cancelar todos" só cancela depois de confirmar, e uma vez', async ({ page, baseURL }) => {
      const bot = await createBot(page, baseURL, `Bot Parados ${size.width}`)
      try {
        const items = [await seed(page, baseURL, bot, { title: 'Parado um', status: 'in_progress' }), await seed(page, baseURL, bot, { title: 'Parado dois', status: 'in_progress' })]
        // An item takes days to go stale: the screen reads the ones in progress as stale, and the cancel does for real what the server would.
        await page.route(new RegExp(`/api/bots/${bot.id}/items$`), async (route) => {
          const response = await route.fetch()
          const groups = await response.json()
          await route.fulfill({ response, json: { ...groups, stale: groups.working, working: groups.stale } })
        })
        let sent = 0
        await page.route('**/api/bot-items/stale-cancel', async (route) => {
          sent++
          const response = await page.request.post('/api/bot-items/status', { headers: headers(baseURL), data: { numbers: items.map((item) => item.number), status: 'canceled' } })
          await route.fulfill({ status: response.status(), json: await response.json() })
        })

        await page.goto(`/bots/${bot.id}`)
        // On a phone the panel of the bot is behind a button.
        if (size.width < 1024) await page.getByTestId('panel-toggle').click()
        const stale = group(page, 'stale')
        const cancelAll = stale.getByTestId('stale-cancel-all')
        const dialog = page.getByRole('dialog', { name: 'Cancelar 2 itens parados?' })
        await cancelAll.click()
        await expect(dialog).toContainText('O bot é avisado na hora')
        await expect(dialog.getByRole('button', { name: 'Manter itens' })).toBeFocused()
        for (const button of await dialog.getByRole('button').all()) await expect(button).toBeInViewport({ ratio: 1 })
        expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBe(0)
        await page.screenshot({ path: test.info().outputPath('confirmar.png') })

        await dialog.getByRole('button', { name: 'Manter itens' }).click()
        await expect(dialog).toHaveCount(0)
        await cancelAll.click()
        await page.keyboard.press('Escape')
        await expect(dialog).toHaveCount(0)
        // Escape closed the question, not what is behind it.
        await expect(cancelAll).toBeVisible()
        expect(sent).toBe(0)

        await cancelAll.click()
        await dialog.getByRole('button', { name: 'Cancelar 2 itens' }).click()
        await expect(page.getByText('2 itens parados cancelados. O bot foi avisado.')).toBeVisible()
        await expect(page.getByRole('button', { name: 'Desfazer' })).toHaveCount(0)
        await expect(stale).toHaveCount(0)
        expect(sent).toBe(1)
      } finally {
        await page.unrouteAll({ behavior: 'ignoreErrors' })
        await remove(page, baseURL, bot.id)
      }
    })
  })
}
