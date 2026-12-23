import type { Page } from '@playwright/test'
import { expect, openSeededSession, test } from './fixtures'

// The seeded server coordinates nothing, so the orchestration is staged: the listings mark the seeded conversation as a
// coordinator, the dock route answers what `server` holds and the socket is one the spec writes to (the backend's
// `orchestration.changed`). `server` plays the backend: a reload of the dock reads it back.

type Row = Record<string, unknown>

const row = (dispatchId: string, title: string, extra: Row = {}): Row => ({
  dispatchId, taskId: `task-${dispatchId}`, title, dispatchStatus: 'dispatched', workerState: 'ready', presence: 'working',
  sessionId: null, agent: 'claude', progressNote: null, progressUpdatedAt: null, dispatchedAt: Math.floor(Date.now() / 1000), questionOpen: false, approvalsOpen: 0,
  failedAt: null, lastFailure: null, ...extra,
})

async function stageDock(page: Page, rows: Row[], options: { notFound?: boolean; patchSessions?: (list: Array<Record<string, unknown>>) => Array<Record<string, unknown>> } = {}) {
  const server = { rows, stops: [] as string[], clears: [] as string[], clearedAll: 0, holdStop: null as Promise<void> | null }
  let socket: { send(message: string): void } | null = null
  await page.routeWebSocket(/\/ws$/, (ws) => { socket = ws })
  const sessionId = (await page.request.get('/api/sessions', { headers: { 'X-Maestro': '1' } }).then((r) => r.json()) as Array<{ session_id: string; title: string }>)
    .find((s) => s.title === 'Explique a estrutura do projeto')!.session_id
  // The listings that feed the sessions store tell that the conversation is a coordinator.
  await page.route(/\/api\/(projects\/\d+\/)?sessions(\?.*)?$/, async (route) => {
    if (route.request().method() !== 'GET') return route.fallback()
    const response = await route.fetch()
    const list = await response.json() as Array<Record<string, unknown>>
    const marked = list.map((s) => (s.session_id === sessionId ? { ...s, orchestration_role: 'coordinator' } : s))
    await route.fulfill({ response, json: options.patchSessions ? options.patchSessions(marked) : marked })
  })
  await page.route(`**/api/orchestration/sessions/${sessionId}/coordinator`, (route) =>
    options.notFound
      ? route.fulfill({ status: 404, json: { detail: 'Sessão não encontrada.' } })
      : route.fulfill({ json: { rows: server.rows, approvals: [], timeline: [] } }))
  await page.route('**/api/orchestration/dispatches/*/stop', async (route) => {
    const id = route.request().url().split('/').at(-2)!
    server.stops.push(id)
    await server.holdStop
    server.rows = server.rows.filter((r) => r.dispatchId !== id)
    await route.fulfill({ json: { dispatchId: id, state: 'stopped', alreadySettled: false } })
  })
  await page.route('**/api/orchestration/dispatches/*/clear', async (route) => {
    const id = route.request().url().split('/').at(-2)!
    server.clears.push(id)
    server.rows = server.rows.filter((r) => r.dispatchId !== id)
    await route.fulfill({ json: { cleared: true } })
  })
  await page.route(`**/api/orchestration/sessions/${sessionId}/clear-failed`, async (route) => {
    const before = server.rows.length
    server.rows = server.rows.filter((r) => r.dispatchStatus !== 'failed' && r.dispatchStatus !== 'circuit_broken')
    server.clearedAll = before - server.rows.length
    await route.fulfill({ json: { cleared: server.clearedAll } })
  })
  await openSeededSession(page)
  return {
    sessionId,
    server,
    async changed() {
      await expect.poll(() => socket !== null).toBe(true)
      socket!.send(JSON.stringify({ session_id: null, seq: 0, type: 'orchestration.changed', data: {} }))
    },
  }
}

const pill = (page: Page) => page.getByTestId('worker-dock-pill')

test('a pílula resume os workers, a lista abre, fecha com Esc e o Parar mostra "Parando…"', async ({ page }) => {
  const staged = await stageDock(page, [
    row('d1', 'Escrever os testes', { dispatchStatus: 'pending', workerState: null }),
    row('d2', 'Migrar o banco', { approvalsOpen: 1 }),
  ])
  await expect(pill(page)).toContainText('1 precisa de você')
  await expect(pill(page)).toHaveAttribute('data-tone', 'person')
  await expect(page.getByTestId('worker-dock-row')).toHaveCount(0)

  await pill(page).click()
  const rows = page.getByTestId('worker-dock-row')
  await expect(rows).toHaveCount(2)
  await expect(rows.nth(0)).toContainText('Escrever os testes')
  await expect(rows.nth(0)).toContainText('Iniciando')
  await expect(rows.nth(1)).toContainText('Esperando você')

  await page.keyboard.press('Escape')
  await expect(rows).toHaveCount(0)
  await expect(pill(page)).toHaveAttribute('aria-expanded', 'false')

  // The person stops the worker that asked for something; the answer is held to see "Parando…".
  let release!: () => void
  staged.server.holdStop = new Promise<void>((resolve) => { release = resolve })
  await pill(page).click()
  await rows.nth(1).getByTestId('worker-dock-stop').click()
  await expect(rows.nth(1)).toContainText('Parando…')
  await expect(rows.nth(1).getByTestId('worker-dock-stop')).toHaveCount(0)
  expect(staged.server.stops).toEqual(['d2'])
  release()
  await expect(rows).toHaveCount(1)
  await expect(pill(page)).toContainText('1 rodando')
  await expect(pill(page)).toHaveAttribute('data-tone', 'working')
})

test('o evento orchestration.changed atualiza o dock e clicar fora fecha a lista', async ({ page }) => {
  const staged = await stageDock(page, [row('d1', 'Escrever os testes', { dispatchStatus: 'pending', workerState: null })])
  await expect(pill(page)).toContainText('1 rodando')
  await pill(page).click()
  await expect(page.getByTestId('worker-dock-row')).toHaveCount(1)

  staged.server.rows = [...staged.server.rows, row('d2', 'Revisar o diff', { questionOpen: true })]
  await staged.changed()
  await expect(page.getByTestId('worker-dock-row')).toHaveCount(2)
  await expect(page.getByTestId('worker-dock-row').nth(1)).toContainText('Esperando quem coordena')
  // Waiting for the coordinator is not "running", but it colors the dot.
  await expect(pill(page)).toContainText('1 rodando')
  await expect(pill(page)).toHaveAttribute('data-tone', 'yellow')

  await page.getByTestId('conversation-scroller').click({ position: { x: 5, y: 5 } })
  await expect(page.getByTestId('worker-dock-row')).toHaveCount(0)
})

test('as falhas ficam na lista até serem limpas', async ({ page }) => {
  const failed = (id: string, extra: Row = {}) =>
    row(id, `Falha ${id}`, { dispatchStatus: 'failed', workerState: 'failed', presence: 'gone', failedAt: 1, lastFailure: 'x', ...extra })
  const staged = await stageDock(page, [
    row('live', 'Em andamento', { dispatchStatus: 'pending', workerState: null }),
    failed('f1'),
    failed('f2', { workerState: 'abandoned' }),
    failed('f3', { dispatchStatus: 'circuit_broken', workerState: null }),
  ])
  await expect(pill(page)).toContainText('3 falharam')
  await pill(page).click()
  const rows = page.getByTestId('worker-dock-row')
  await expect(rows).toHaveCount(4)
  await expect(rows.nth(2)).toContainText('Parou inesperadamente')

  await rows.nth(1).getByTestId('worker-dock-clear').click()
  await expect(rows).toHaveCount(3)
  expect(staged.server.clears).toEqual(['f1'])

  await page.getByTestId('worker-dock-clear-failed').click()
  await expect(rows).toHaveCount(1)
  await expect(page.getByTestId('worker-dock-clear-failed')).toHaveCount(0)
  await expect(pill(page)).toContainText('1 rodando')
})

test('um 404 do dock não mostra nada nem erro da aplicação', async ({ page, consoleErrors }) => {
  const dockRequests: number[] = []
  page.on('response', (response) => {
    if (response.url().includes('/api/orchestration/sessions/') && response.url().endsWith('/coordinator')) dockRequests.push(response.status())
  })
  const staged = await stageDock(page, [], { notFound: true })
  await expect.poll(() => dockRequests).toContain(404)
  await staged.changed()
  await expect.poll(() => dockRequests.length).toBeGreaterThan(1)
  await expect(page.getByTestId('worker-dock')).toHaveCount(0)
  await expect(page.getByTestId('worker-dock-pill')).toHaveCount(0)
  // The composer is still there: the conversation works as any other.
  await expect(page.locator('textarea').first()).toBeVisible()
  // The browser logs the 404 itself ("Failed to load resource"); that is the only message let through.
  const own = consoleErrors.filter((message) => !/Failed to load resource.*404/.test(message))
  expect(own).toEqual([])
  consoleErrors.length = 0
})

const otherSessions = async (page: Page, coordinator = 'Explique a estrutura do projeto') =>
  (await page.request.get('/api/sessions', { headers: { 'X-Maestro': '1' } }).then((r) => r.json()) as Array<{ session_id: string; title: string }>)
    .filter((s) => s.title !== coordinator)

test('o Parar mostra "Já parado" no 409 e o erro genérico nos outros casos, e a linha fica para tentar de novo', async ({ page, consoleErrors }) => {
  await stageDock(page, [row('d1', 'Migrar o banco'), row('d2', 'Escrever os testes')])
  let status = 409
  await page.route('**/api/orchestration/dispatches/*/stop', (route) => route.fulfill({ status, json: { detail: 'x' } }))
  await pill(page).click()
  const rows = page.getByTestId('worker-dock-row')
  await rows.nth(0).getByTestId('worker-dock-stop').click()
  await expect(rows.nth(0).getByTestId('worker-dock-error')).toHaveText('Já parado')
  await expect(rows.nth(0).getByTestId('worker-dock-stop')).toBeVisible()
  status = 500
  await rows.nth(1).getByTestId('worker-dock-stop').click()
  await expect(rows.nth(1).getByTestId('worker-dock-error')).toHaveText('Não dá para parar agora')
  await expect(rows.nth(1).getByTestId('worker-dock-stop')).toBeVisible()
  await expect(rows).toHaveCount(2)
  // The browser logs the failed responses itself; nothing else may be logged.
  expect(consoleErrors.filter((m) => !/Failed to load resource.*(409|500)/.test(m))).toEqual([])
  consoleErrors.length = 0
})

test('a linha de um worker rodando mostra a nota com a idade e o clique leva à conversa dele', async ({ page }) => {
  const [worker] = await otherSessions(page)
  await stageDock(page, [row('d1', 'Migrar o banco', {
    sessionId: worker.session_id, progressNote: 'Rodando as migrations', progressUpdatedAt: Math.floor(Date.now() / 1000) - 3 * 60 - 5,
  })], { patchSessions: (list) => list.map((s) => (s.session_id === worker.session_id ? { ...s, state: 'running' } : s)) })
  await expect(pill(page)).toContainText('1 rodando')
  await pill(page).click()
  const first = page.getByTestId('worker-dock-row').first()
  await expect(first.getByTestId('worker-dock-detail')).toHaveText('Rodando as migrations, há 3 min')
  await first.getByRole('link', { name: 'Migrar o banco' }).click()
  await expect(page).toHaveURL(new RegExp(`/sessions/${worker.session_id}$`))
})

test('a pílula pega o tom pior entre os workers e o ocioso fica verde', async ({ page }) => {
  const [idle, limited] = await otherSessions(page)
  await stageDock(page, [
    row('d1', 'Parado', { sessionId: idle.session_id }),
    row('d2', 'No limite', { sessionId: limited.session_id }),
    row('d3', 'Sem sessão', { sessionId: 'nao-existe' }),
  ], { patchSessions: (list) => list.map((s) => (s.session_id === limited.session_id ? { ...s, state: 'error', error: 'Limite da assinatura atingido.' } : s)) })
  await expect(pill(page)).toHaveAttribute('data-tone', 'yellow')
  await expect(pill(page)).toContainText('3 ajudantes')
  await pill(page).click()
  const rows = page.getByTestId('worker-dock-row')
  await expect(rows.nth(0)).toHaveAttribute('data-tone', 'green')
  await expect(rows.nth(1)).toContainText('No limite de uso')
  await expect(rows.nth(2)).toContainText('Estado indisponível')
  await expect(rows.nth(2)).toHaveAttribute('data-tone', 'gray')
})

// The app has no narrow layout (at 360 px the sidebar leaves the conversation about 70 px), so the width check is at 800 px.
test('a lista cabe na coluna e corta o título comprido, sem rolagem horizontal, nos temas Maestro e Dracula', async ({ page }) => {
  await page.setViewportSize({ width: 800, height: 740 })
  await stageDock(page, [
    row('d1', 'Uma tarefa com um título bem comprido para forçar o corte do texto na linha', { approvalsOpen: 1 }),
    row('d2', 'Falha', { dispatchStatus: 'failed', workerState: 'failed', failedAt: 1, lastFailure: 'x' }),
  ])
  for (const theme of [null, 'dracula']) {
    await page.evaluate((t) => { if (t) document.documentElement.setAttribute('data-theme', t); else document.documentElement.removeAttribute('data-theme') }, theme)
    if (!await page.getByTestId('worker-dock-list').isVisible()) await pill(page).click()
    const list = page.getByTestId('worker-dock-list')
    await expect(list).toBeVisible()
    const box = (await list.boundingBox())!
    expect(box.x).toBeGreaterThanOrEqual(0)
    expect(box.x + box.width).toBeLessThanOrEqual(800)
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
    await expect(page.getByTestId('worker-dock-row').nth(0).getByTestId('worker-dock-stop')).toBeInViewport()
    await expect(page.getByTestId('worker-dock-row').nth(1).getByTestId('worker-dock-clear')).toBeInViewport()
    await page.screenshot({ path: `test-results/dock-800-${theme ?? 'maestro'}.png` })
  }
})
