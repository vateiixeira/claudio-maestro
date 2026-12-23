import type { Page } from '@playwright/test'
import { expect, openSeededSession, test } from './fixtures'

// The run of a request drawn with its real times, the answers that fold once they are no longer the last, and the ways of
// using a text again. The turns are appended to the snapshot of a seeded conversation.
type Item = Record<string, unknown>
const T0 = 1794960000
const user = (id: string, body: string, at: number): Item => ({ type: 'user', id, text: body, images: [], at, remote: false, terminal_run: null, terminal_snippets: [] })
const text = (id: string, body: string, at: number): Item => ({ type: 'text', id, text: body, streaming: false, parent_tool_use_id: null, at })
const tool = (id: string, name: string, input: Item, at: number, isError = false): Item => ({
  type: 'tool', id, tool_use_id: `tu-${id}`, name, input, result: { content: 'pronto', is_error: isError, truncated: false }, streaming: false, parent_tool_use_id: null, at,
})
const run = (prefix: string, question: string, at: number): Item[] => [
  user(`${prefix}-u`, question, at),
  tool(`${prefix}-read`, 'Read', { file_path: '/tmp/loja/pedido.py' }, at + 5),
  tool(`${prefix}-edit`, 'Edit', { file_path: '/tmp/loja/pedido.py', old_string: 'a', new_string: 'b' }, at + 20),
  tool(`${prefix}-test`, 'Bash', { command: 'uv run pytest', description: 'Rodar os testes' }, at + 30, true),
  text(`${prefix}-t`, `Resposta de ${question}`, at + 60),
]

async function stage(page: Page, items: Item[], patch: Item = {}) {
  await page.route(/\/api\/sessions\/[0-9a-f-]+$/, async (route) => {
    if (route.request().method() !== 'GET') return route.fallback()
    const response = await route.fetch()
    const snapshot = await response.json()
    await route.fulfill({ response, json: { ...snapshot, ...patch, items: [...snapshot.items, ...items] } })
  })
}

test('a pauta desenha cada passo na hora em que começou e tocar nele conta o que foi', async ({ page }) => {
  await stage(page, run('a', 'Arrume o pedido', T0))
  await openSeededSession(page)
  // One thin line at the top of the answer until it is opened.
  const toggle = page.getByTestId('score-toggle').last()
  await expect(toggle).toHaveAttribute('aria-expanded', 'false')
  await toggle.click()
  const score = page.getByTestId('turn-score').last()
  await expect(score.getByTestId('score-note')).toHaveCount(3)
  // Left to right in the order they began; the longest step is the widest note.
  const boxes = await Promise.all(['a-read', 'a-edit', 'a-test'].map((id) => score.locator(`[data-note="${id}"]`).boundingBox()))
  expect(boxes[0]!.x).toBeLessThan(boxes[1]!.x)
  expect(boxes[1]!.x).toBeLessThan(boxes[2]!.x)
  expect(boxes[2]!.width).toBeGreaterThan(boxes[1]!.width)

  await score.locator('[data-note="a-test"]').click()
  const detail = score.getByTestId('score-detail')
  await expect(detail).toContainText('falhou')
  await expect(detail).toContainText('30 s')
  // The arrows walk the steps.
  await page.keyboard.press('ArrowLeft')
  await expect(score.locator('[data-note="a-edit"]')).toBeFocused()
  await expect(detail).toContainText('10 s')
  await detail.getByTestId('score-open').click()
  await expect(page.locator('[data-row-id="a-edit"]')).toBeInViewport()
})

test('o pedido que deixou de ser o último se dobra na resposta e abre de novo com um toque', async ({ page }) => {
  await stage(page, [...run('a', 'Arrume o pedido', T0), ...run('b', 'Agora o estoque', T0 + 100)])
  await openSeededSession(page)
  const first = page.getByTestId('turn').filter({ hasText: 'Arrume o pedido' })
  await expect(first.getByText('Resposta de Arrume o pedido')).toBeVisible()
  await expect(first.getByTestId('turn-score-compact')).toBeVisible()
  await expect(first.getByTestId('turn-score')).toHaveCount(0)
  const fold = first.getByTestId('turn-fold')
  await expect(fold).toHaveText('Ver os passos')
  await fold.click()
  await expect(first.getByTestId('turn-score')).toBeVisible()
  await expect(fold).toHaveText('Esconder os passos')
  // The last one is never folded.
  await expect(page.getByTestId('turn').last().getByTestId('score-toggle')).toBeVisible()
  await expect(page.getByTestId('turn').last().getByTestId('turn-fold')).toHaveCount(0)
})

test('os dias ficam escritos e o texto de um envio que falhou volta para o campo', async ({ page }) => {
  // After the seeded messages: what is older than the last date starts no day.
  const now = Math.floor(Date.now() / 1000)
  await stage(page, [...run('a', 'Arrume o pedido', now), user('b-u', 'Tente este texto', now + 86400)], { state: 'error', error: 'A conexão caiu.' })
  await openSeededSession(page)
  await expect(page.getByTestId('day-mark').last()).toBeVisible()
  expect(await page.getByTestId('day-mark').count()).toBeGreaterThanOrEqual(2)
  const composer = page.getByRole('combobox', { name: 'Mensagem', exact: true })
  await expect(composer).toHaveValue('')
  await page.getByTestId('reuse-failed').click()
  await expect(composer).toHaveValue('Tente este texto')
  await expect(composer).toBeFocused()
})
