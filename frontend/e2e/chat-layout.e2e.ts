import type { Page } from '@playwright/test'
import { expect, openSeededSession, test } from './fixtures'

// The conversation reads as a chat: what the person sent on the right, in a bubble; the answer on the left, as open text
// that long code and tables can use. The items are appended to the snapshot of a seeded conversation.
type Item = Record<string, unknown>
const T0 = 1794960000
const user = (id: string, body: string, at: number, extra: Item = {}): Item => ({ type: 'user', id, text: body, images: [], at, remote: false, terminal_run: null, terminal_snippets: [], ...extra })
const text = (id: string, body: string, at: number): Item => ({ type: 'text', id, text: body, streaming: false, parent_tool_use_id: null, at })
const LONG = `Pronto.\n\n\`\`\`ts\nconst total = ${'pedido.itens + '.repeat(20)}0\n\`\`\`\n\n| ${'Coluna larga | '.repeat(8)}\n|${'---|'.repeat(8)}\n| ${'valor comprido | '.repeat(8)}`
const ITEMS = [
  user('c1', 'Arrume o carrinho', T0), text('d1', 'Arrumei.', T0 + 5),
  user('c2', 'Valeu', T0 + 60), user('c3', `Agora suba. ${'Confira cada etapa antes de seguir. '.repeat(8)}`, T0 + 70), text('d3', LONG, T0 + 90),
]

async function stage(page: Page, items: Item[], patch: Item = {}) {
  await page.route(/\/api\/sessions\/[0-9a-f-]+$/, async (route) => {
    if (route.request().method() !== 'GET') return route.fallback()
    const response = await route.fetch()
    const snapshot = await response.json()
    await route.fulfill({ response, json: { ...snapshot, ...patch, items: [...snapshot.items, ...items] } })
  })
}
const bubble = (page: Page, id: string) => page.locator(`[data-test="user-message-card"][data-item-id="${id}"]`)
const answer = (page: Page, id: string) => page.locator(`[data-item-id="${id}"]`).filter({ has: page.locator('.answer') })
const box = async (locator: ReturnType<typeof bubble>) => (await locator.boundingBox())!

for (const width of [390, 768, 1024, 1440, 1920]) {
  test(`em ${width} px a pessoa fica à direita, o agente à esquerda, e nada rola de lado`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    await stage(page, ITEMS)
    await openSeededSession(page)
    await expect(answer(page, 'd3')).toBeVisible()
    const field = await box(page.getByTestId('composer-frame'))
    const middle = field.x + field.width / 2
    const [short, long, reply] = [await box(bubble(page, 'c2')), await box(bubble(page, 'c3')), await box(answer(page, 'd1'))]
    // Both end on the same edge, near the end of the field; the short one is only as wide as its words.
    expect(Math.abs((short.x + short.width) - (long.x + long.width))).toBeLessThanOrEqual(1)
    expect(field.x + field.width - (long.x + long.width)).toBeLessThanOrEqual(6)
    expect(short.x).toBeGreaterThan(middle)
    expect(long.width).toBeLessThanOrEqual(field.width * 0.86)
    expect(long.x).toBeGreaterThan(reply.x)
    expect(reply.x).toBeLessThan(middle)
    // Two in a row are a group: closer to each other than to what came before.
    expect(long.y - (short.y + short.height)).toBeLessThanOrEqual(8)
    const overflow = await page.evaluate(() => {
      const scroller = document.querySelector('[data-test="conversation-scroller"]')!
      return [document.documentElement.scrollWidth - document.documentElement.clientWidth, scroller.scrollWidth - scroller.clientWidth]
    })
    expect(overflow).toEqual([0, 0])
  })
}

test('o que está na fila aparece depois do trabalho em curso, só no contorno', async ({ page }) => {
  await page.routeWebSocket(/\/ws$/, () => {})
  await stage(page, [
    user('c1', 'Arrume o carrinho', T0), text('d1', 'Começando.', T0 + 5), user('c2', 'Depois rode o lint', T0 + 20, { pending: true }),
  ], { state: 'running', turn_started_at: Math.floor(Date.now() / 1000) - 30 })
  await openSeededSession(page)
  await expect(bubble(page, 'c2')).toContainText('Na fila')
  await expect(bubble(page, 'c2')).toHaveCSS('background-color', 'rgba(0, 0, 0, 0)')
  await expect(bubble(page, 'c1')).not.toHaveCSS('background-color', 'rgba(0, 0, 0, 0)')
  await expect(page.getByTestId('turn').filter({ hasText: 'Começando.' }).getByTestId('turn-end')).toHaveCount(0)
  await expect(page.getByTestId('turn-live')).toBeVisible()
})

test('o teclado chega a "Usar de novo" e devolve o texto ao campo', async ({ page }) => {
  await stage(page, ITEMS)
  await openSeededSession(page)
  await bubble(page, 'c2').focus()
  await page.keyboard.press('Tab')
  const reuse = page.getByTestId('user-message-row').filter({ has: bubble(page, 'c2') }).getByRole('button', { name: 'Usar de novo' })
  await expect(reuse).toBeFocused()
  await expect(reuse).toHaveCSS('opacity', '1')
  await page.keyboard.press('Enter')
  await expect(page.getByRole('combobox', { name: 'Mensagem', exact: true })).toHaveValue('Valeu')
})
