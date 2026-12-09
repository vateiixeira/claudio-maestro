import type { Page } from '@playwright/test'
import { expect, openSeededSession, test } from './fixtures'

// The seeded server coordinates nothing, so the orchestration is staged like in `orchestration-dock.e2e.ts`: the listings
// mark the seeded conversation as a coordinator, the dock route answers what `server` holds and the socket is one the
// spec writes to. `server` plays the backend: answering a request takes it off the list, and a reload reads it back.

type Row = Record<string, unknown>

const approval = (approvalId: string, title: string, extra: Row = {}): Row => ({
  approvalId, dispatchId: `ctx_${approvalId}`, title, detail: 'rm -rf build', reason: null, tool: 'Bash',
  taskTitle: 'Limpar a pasta', workerSessionId: null, createdAt: 1, ...extra,
})

const worker: Row = {
  dispatchId: 'ctx_a1', taskId: 'task-1', title: 'Limpar a pasta', dispatchStatus: 'dispatched', workerState: 'ready', presence: 'prompt',
  sessionId: null, agent: 'claude', progressNote: null, progressUpdatedAt: null, dispatchedAt: Math.floor(Date.now() / 1000), questionOpen: false,
  approvalsOpen: 1, failedAt: null, lastFailure: null,
}

async function stage(page: Page, approvals: Row[], answer: { status?: number; body?: unknown; keep?: boolean } = {}) {
  const server = { approvals, answers: [] as Array<{ id: string; body: unknown }>, hold: null as Promise<void> | null }
  let socket: { send(message: string): void } | null = null
  await page.routeWebSocket(/\/ws$/, (ws) => { socket = ws })
  const sessionId = (await page.request.get('/api/sessions', { headers: { 'X-Maestro': '1' } }).then((r) => r.json()) as Array<{ session_id: string; title: string }>)
    .find((s) => s.title === 'Explique a estrutura do projeto')!.session_id
  await page.route(/\/api\/(projects\/\d+\/)?sessions(\?.*)?$/, async (route) => {
    if (route.request().method() !== 'GET') return route.fallback()
    const response = await route.fetch()
    const list = await response.json() as Array<Record<string, unknown>>
    await route.fulfill({ response, json: list.map((s) => (s.session_id === sessionId ? { ...s, orchestration_role: 'coordinator' } : s)) })
  })
  await page.route(`**/api/orchestration/sessions/${sessionId}/coordinator`, (route) =>
    route.fulfill({ json: { rows: [worker], approvals: server.approvals, timeline: [] } }))
  await page.route('**/api/orchestration/approvals/*', async (route) => {
    const id = route.request().url().split('/').at(-1)!
    server.answers.push({ id, body: route.request().postDataJSON() })
    await server.hold
    if (answer.status && answer.status !== 200) {
      if (!answer.keep) server.approvals = server.approvals.filter((a) => a.approvalId !== id)
      return route.fulfill({ status: answer.status, json: answer.body ?? { detail: 'x' } })
    }
    server.approvals = server.approvals.filter((a) => a.approvalId !== id)
    const decision = (route.request().postDataJSON() as { decision: string }).decision
    await route.fulfill({ json: { approvalId: id, dispatchId: `ctx_${id}`, decision, option: decision === 'allow' ? 'allow_once' : 'deny', reasonMessageId: null } })
  })
  await openSeededSession(page)
  return {
    server,
    async changed() {
      await expect.poll(() => socket !== null).toBe(true)
      socket!.send(JSON.stringify({ session_id: null, seq: 0, type: 'orchestration.changed', data: {} }))
    },
  }
}

const cards = (page: Page) => page.getByTestId('worker-approval-card')

test('Permitir no chat do coordenador envia a decisão e o cartão some', async ({ page }) => {
  const staged = await stage(page, [approval('a1', 'Permitir Bash?', { reason: 'Apaga o build antigo' })])
  await expect(cards(page)).toHaveCount(1)
  const card = cards(page).first()
  await expect(card).toContainText('Permitir Bash?')
  await expect(card).toContainText('Limpar a pasta')
  await expect(card).toContainText('rm -rf build')
  await expect(card).toContainText('Motivo: Apaga o build antigo')
  // The block sits above the dock, which sits above the composer.
  const column = page.getByTestId('chat-composer-column')
  const order = await column.evaluate((el) => {
    const names = ['worker-approvals', 'worker-dock'].map((t) => Array.from(el.children).findIndex((c) => (c as HTMLElement).dataset.test === t))
    return { names, textarea: Array.from(el.children).findIndex((c) => c.querySelector('textarea')) }
  })
  expect(order.names[0]).toBeGreaterThanOrEqual(0)
  expect(order.names[0]).toBeLessThan(order.names[1]!)
  expect(order.names[1]).toBeLessThan(order.textarea)

  let release!: () => void
  staged.server.hold = new Promise<void>((resolve) => { release = resolve })
  await card.getByTestId('worker-approval-allow').click()
  await expect(card.getByTestId('worker-approval-allow')).toBeDisabled()
  await expect(card.getByTestId('worker-approval-deny')).toBeDisabled()
  release()
  await expect(cards(page)).toHaveCount(0)
  await expect(page.getByTestId('worker-approvals')).toHaveCount(0)
  expect(staged.server.answers).toEqual([{ id: 'a1', body: { decision: 'allow' } }])
})

test('Negar envia deny', async ({ page }) => {
  const staged = await stage(page, [approval('a1', 'Permitir Bash?')])
  await cards(page).first().getByTestId('worker-approval-deny').click()
  await expect(cards(page)).toHaveCount(0)
  expect(staged.server.answers).toEqual([{ id: 'a1', body: { decision: 'deny' } }])
})

test('com mais de uma aberta mostra a primeira e "Mostrar" abre as outras', async ({ page }) => {
  const staged = await stage(page, [approval('a1', 'Primeira'), approval('a2', 'Segunda'), approval('a3', 'Terceira')])
  await expect(cards(page)).toHaveCount(1)
  await expect(page.getByTestId('worker-approvals-more')).toContainText('2 mais esperando você')
  await page.getByTestId('worker-approvals-toggle').click()
  await expect(cards(page)).toHaveCount(3)
  await page.getByTestId('worker-approvals-toggle').click()
  await expect(cards(page)).toHaveCount(1)

  await cards(page).first().getByTestId('worker-approval-allow').click()
  await expect(cards(page).first()).toContainText('Segunda')
  await expect(page.getByTestId('worker-approvals-more')).toContainText('1 mais esperando você')
  expect(staged.server.answers.map((a) => a.id)).toEqual(['a1'])

  // Answered elsewhere (the conversation of the worker): the event takes it off.
  staged.server.approvals = []
  await staged.changed()
  await expect(page.getByTestId('worker-approvals')).toHaveCount(0)
})

test('um 409 mostra "Já respondido" e o cartão some', async ({ page, consoleErrors }) => {
  await stage(page, [approval('a1', 'Permitir Bash?')], { status: 409, body: { detail: { code: 'approval_not_open', message: 'x' } } })
  await cards(page).first().getByTestId('worker-approval-allow').click()
  await expect(cards(page)).toHaveCount(0)
  await expect(page.getByTestId('worker-approval-notice')).toHaveText('Já respondido')
  // The browser logs the 409 itself ("Failed to load resource"); that is the only message let through.
  expect(consoleErrors.filter((m) => !/Failed to load resource.*409/.test(m))).toEqual([])
  consoleErrors.length = 0
})

test('outro erro mantém o cartão e deixa tentar de novo', async ({ page, consoleErrors }) => {
  await stage(page, [approval('a1', 'Permitir Bash?')], { status: 500, body: { detail: 'Falhou' }, keep: true })
  await cards(page).first().getByTestId('worker-approval-allow').click()
  await expect(page.getByTestId('worker-approval-error')).toHaveText('Não deu para responder agora')
  await expect(cards(page)).toHaveCount(1)
  await expect(cards(page).first().getByTestId('worker-approval-allow')).toBeEnabled()
  expect(consoleErrors.filter((m) => !/Failed to load resource.*500/.test(m))).toEqual([])
  consoleErrors.length = 0
})

test('detalhe longo vem dobrado e "Mostrar mais" abre; o cartão cabe na coluna nos temas Maestro e Dracula', async ({ page }) => {
  await page.setViewportSize({ width: 800, height: 740 })
  const long = Array.from({ length: 14 }, (_, i) => `linha ${i + 1} do comando`).join('\n')
  await stage(page, [approval('a1', 'Permitir Bash?', { detail: long, taskTitle: 'Uma tarefa com um título bem comprido para forçar o corte do texto na linha' })])
  const detail = page.getByTestId('worker-approval-detail')
  const folded = (await detail.boundingBox())!.height
  await expect(page.getByTestId('worker-approval-detail-toggle')).toHaveText('Mostrar mais')
  await page.getByTestId('worker-approval-detail-toggle').click()
  expect((await detail.boundingBox())!.height).toBeGreaterThan(folded)
  await expect(page.getByTestId('worker-approval-detail-toggle')).toHaveText('Mostrar menos')
  await page.getByTestId('worker-approval-detail-toggle').click()
  for (const theme of [null, 'dracula']) {
    await page.evaluate((t) => { if (t) document.documentElement.setAttribute('data-theme', t); else document.documentElement.removeAttribute('data-theme') }, theme)
    const box = (await cards(page).first().boundingBox())!
    expect(box.x).toBeGreaterThanOrEqual(0)
    expect(box.x + box.width).toBeLessThanOrEqual(800)
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
    await expect(page.getByTestId('worker-approval-allow')).toBeInViewport()
    await expect(page.getByTestId('worker-approval-deny')).toBeInViewport()
  }
})

test('com várias aprovações abertas e o dock, o campo de mensagem continua na tela a 800 px', async ({ page }) => {
  await page.setViewportSize({ width: 800, height: 740 })
  const long = Array.from({ length: 14 }, (_, i) => `linha ${i + 1} do comando`).join('\n')
  await stage(page, [approval('a1', 'Primeira', { detail: long, reason: 'Porque sim' }), approval('a2', 'Segunda', { detail: long }), approval('a3', 'Terceira', { detail: long })])
  const textarea = page.getByTestId('chat-composer-column').locator('textarea').first()
  await expect(textarea).toBeInViewport()
  await page.getByTestId('worker-approvals-toggle').click()
  await expect(cards(page)).toHaveCount(3)
  await expect(textarea).toBeInViewport()
  await expect(page.getByTestId('worker-dock')).toBeVisible()
  // With every detail open the block scrolls inside itself, and the buttons of the last card are reachable there.
  for (const toggle of await page.getByTestId('worker-approval-detail-toggle').all()) await toggle.click()
  await expect(textarea).toBeInViewport()
  await expect(page.getByTestId('worker-dock')).toBeVisible()
  const block = page.getByTestId('worker-approvals')
  expect(await block.evaluate((el) => el.scrollHeight > el.clientHeight)).toBe(true)
  await cards(page).last().getByTestId('worker-approval-allow').scrollIntoViewIfNeeded()
  await expect(cards(page).last().getByTestId('worker-approval-allow')).toBeInViewport()
  await expect(textarea).toBeInViewport()
})

test('uma conversa que não é coordenadora não mostra o bloco de aprovações', async ({ page }) => {
  await openSeededSession(page)
  await expect(page.getByTestId('worker-approvals')).toHaveCount(0)
  await expect(page.getByTestId('worker-approval-card')).toHaveCount(0)
})

test('o detalhe dobrado mostra no máximo 6 linhas, sem pedaço da sétima', async ({ page }) => {
  const long = Array.from({ length: 14 }, (_, i) => `linha ${i + 1} do comando`).join('\n')
  await stage(page, [approval('a1', 'Permitir Bash?', { detail: long })])
  const detail = page.getByTestId('worker-approval-detail')
  await expect(detail).toBeVisible()
  const { lineHeight, folded, frame } = await detail.evaluate((el) => ({
    lineHeight: parseFloat(getComputedStyle(el).lineHeight),
    folded: el.getBoundingClientRect().height,
    frame: (el.parentElement as HTMLElement).getBoundingClientRect().height,
  }))
  // Six lines of text, and the frame is those lines plus its padding: nothing of a seventh fits in it.
  expect(folded).toBeLessThanOrEqual(lineHeight * 6 + 1)
  expect(frame).toBeLessThan(lineHeight * 6 + 24 + 4)
  // What the clamp hides is the lines after the sixth: the visible part of the text ends where the sixth line ends.
  expect(await detail.evaluate((el) => el.scrollHeight)).toBeGreaterThan(lineHeight * 12)
})
