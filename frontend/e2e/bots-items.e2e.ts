import type { Locator, Page } from '@playwright/test'
import { createBot, remove, seed } from './bots-items-support'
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
      // Abertos por padrão: Precisa de você, Em andamento e Aguardando; Planejado começa dobrado.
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

  test('adiar para amanhã tira o item da lista e leva a Adiados; desadiar devolve', async ({ page, baseURL }) => {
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
      await page.getByRole('menuitem', { name: 'Desadiar' }).click()
      await expect(group(page, 'snoozed')).toHaveCount(0)
      await expect(rows(group(page, 'working'))).toHaveCount(2)
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })

  test('filtro "Só precisa de você", chip que remove e vazio filtrado', async ({ page, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Itens Filtro')
    try {
      await seed(page, baseURL, bot, { title: 'Só andando', status: 'in_progress' })
      await seed(page, baseURL, bot, { title: 'Preciso de você', status: 'needs_you', question: { text: 'Posso?' } })
      await page.goto(`/bots/${bot.id}`)
      await expect(rowOf(page, 'Só andando')).toBeVisible()

      await page.getByRole('button', { name: 'Filtrar itens' }).click()
      await page.getByRole('menuitemcheckbox', { name: 'Só precisa de você' }).click()
      await page.keyboard.press('Escape')
      await expect(rowOf(page, 'Só andando')).toHaveCount(0)
      await expect(rowOf(page, 'Preciso de você')).toBeVisible()
      await expect(page.getByTestId('filter-chip')).toContainText('Precisa de você')

      // Tirar o chip desfaz o filtro.
      await page.getByRole('button', { name: 'Remover o filtro Precisa de você' }).click()
      await expect(rowOf(page, 'Só andando')).toBeVisible()

      // Filtro por chat: sem itens do chat escolhido... o Home Chat tem todos, então fica o conjunto inteiro.
      await page.getByRole('button', { name: 'Filtrar itens' }).click()
      await page.getByRole('menuitemcheckbox', { name: 'Home Chat' }).click()
      await page.keyboard.press('Escape')
      await expect(page.getByTestId('filter-chip')).toContainText('Home Chat')
      await expect(rowOf(page, 'Só andando')).toBeVisible()
      await page.getByRole('button', { name: 'Limpar filtros' }).click()
      await expect(page.getByTestId('filter-chip')).toHaveCount(0)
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
      await page.getByRole('menuitemcheckbox', { name: 'Só precisa de você' }).click()
      await page.keyboard.press('Escape')
      await expect(page.getByTestId('items-empty-filtered')).toContainText('Nada precisa de você.')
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
