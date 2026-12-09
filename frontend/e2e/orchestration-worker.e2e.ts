import type { Page } from '@playwright/test'
import { expect, openSeededSession, test } from './fixtures'

// The seeded server runs no worker, so the orchestration is staged: the listings mark the seeded conversation as a
// worker, the strip route answers what `server` holds and the socket is one the spec writes to (the backend's
// `orchestration.changed`). `server` plays the backend: a reread of the strip reads it back.

type Lifetime = Record<string, unknown>

const lifetime = (extra: Lifetime = {}): Lifetime => ({
  dispatchId: 'ctx_1', status: 'dispatched', coordinatorSessionId: null, coordinatorTitle: null,
  releaseState: 'armed', autoReleaseAt: null, keptOpenBy: null, autoReleaseEnabled: true, ...extra,
})

async function stageWorker(page: Page, initial: Lifetime | null, options: { state?: string; unread?: boolean; role?: string | null } = {}) {
  const server = { lifetime: initial, keeps: [] as boolean[] }
  let socket: { send(message: string): void } | null = null
  await page.routeWebSocket(/\/ws$/, (ws) => { socket = ws })
  const all = await page.request.get('/api/sessions', { headers: { 'X-Maestro': '1' } }).then((r) => r.json()) as Array<{ session_id: string; title: string }>
  const sessionId = all.find((s) => s.title === 'Explique a estrutura do projeto')!.session_id
  const coordinator = all.find((s) => s.title !== 'Explique a estrutura do projeto')!
  // The listings that feed the sessions store tell that the conversation is a worker.
  await page.route(/\/api\/(projects\/\d+\/)?sessions(\?.*)?$/, async (route) => {
    if (route.request().method() !== 'GET') return route.fallback()
    const response = await route.fetch()
    const list = await response.json() as Array<Record<string, unknown>>
    await route.fulfill({
      response,
      json: list.map((s) => (s.session_id === sessionId ? { ...s, orchestration_role: options.role === undefined ? 'worker' : options.role, unread: options.unread ?? false, ...(options.state ? { state: options.state } : {}) } : s)),
    })
  })
  await page.route(`**/api/orchestration/sessions/${sessionId}/worker`, (route) => route.fulfill({ json: server.lifetime }))
  await page.route('**/api/orchestration/dispatches/*/keep-open', async (route) => {
    const keep = (route.request().postDataJSON() as { keep: boolean }).keep
    server.keeps.push(keep)
    const current = server.lifetime!
    server.lifetime = keep
      ? { ...current, releaseState: 'retained', keptOpenBy: 'user_kept', autoReleaseAt: null }
      : { ...current, releaseState: 'armed', keptOpenBy: null, autoReleaseAt: Math.floor(Date.now() / 1000) + 120 }
    await route.fulfill({ json: { dispatchId: 'ctx_1', keptOpen: keep, keptOpenBy: keep ? 'user_kept' : null, release: (server.lifetime as Lifetime).releaseState, autoReleaseAt: null } })
  })
  await openSeededSession(page)
  return {
    server,
    sessionId,
    coordinator,
    async changed() {
      await expect.poll(() => socket !== null).toBe(true)
      socket!.send(JSON.stringify({ session_id: null, seq: 0, type: 'orchestration.changed', data: {} }))
    },
  }
}

const banner = (page: Page) => page.getByTestId('worker-lifetime-banner')

test('a faixa mostra o selo do coordenador, a contagem e o "Manter aberta" que vira "Mantida aberta"', async ({ page }) => {
  const all = await page.request.get('/api/sessions', { headers: { 'X-Maestro': '1' } }).then((r) => r.json()) as Array<{ session_id: string; title: string }>
  const coordinator = all.find((s) => s.title !== 'Explique a estrutura do projeto')!
  const staged = await stageWorker(page, lifetime({
    coordinatorSessionId: coordinator.session_id, coordinatorTitle: coordinator.title, autoReleaseAt: Math.floor(Date.now() / 1000) + 100,
  }))
  await expect(banner(page)).toBeVisible()
  await expect(banner(page)).toContainText('Terminou · fecha em')
  await expect(banner(page).getByTestId('worker-lifetime-text')).toHaveText(/fecha em [01]:\d\d$/)
  await expect(page.getByTestId('worker-lifetime-progress')).toBeVisible()
  await expect(page.getByTestId('worker-lifetime-coordinator')).toHaveText(`Worker de ${coordinator.title}`)

  await page.getByTestId('worker-lifetime-keep').click()
  await expect(banner(page)).toContainText('Mantida aberta')
  await expect(page.getByTestId('worker-lifetime-progress')).toHaveCount(0)
  expect(staged.server.keeps).toEqual([true])

  await page.getByTestId('worker-lifetime-allow').click()
  await expect(banner(page)).toContainText('Terminou · fecha em')
  expect(staged.server.keeps).toEqual([true, false])

  await page.getByTestId('worker-lifetime-coordinator').click()
  await expect(page).toHaveURL(new RegExp(`/sessions/${coordinator.session_id}$`))
  await expect(banner(page)).toHaveCount(0)
})

test('o worker trabalhando mostra o aviso do fim, e o orchestration.changed tira a faixa quando ele é fechado', async ({ page }) => {
  const staged = await stageWorker(page, lifetime(), { state: 'running' })
  await expect(banner(page)).toContainText('Fecha 2 min depois de terminar')
  // Without a coordinator (deleted): only "Worker", not a link.
  await expect(page.getByTestId('worker-lifetime-coordinator')).toHaveText('Worker')
  await expect(banner(page).getByRole('link')).toHaveCount(0)

  staged.server.lifetime = lifetime({ releaseState: 'released' })
  await staged.changed()
  await expect(banner(page)).toHaveCount(0)
})

test('mantida pelo coordenador diz "Fica aberta", sem botões', async ({ page }) => {
  await stageWorker(page, lifetime({ releaseState: 'retained', keptOpenBy: 'user_requested' }))
  await expect(banner(page)).toContainText('Fica aberta')
  await expect(page.getByTestId('worker-lifetime-keep')).toHaveCount(0)
  await expect(page.getByTestId('worker-lifetime-allow')).toHaveCount(0)
})

test('conversa que não é worker (resposta null) fica sem faixa, e a barra lateral marca o worker', async ({ page }) => {
  await stageWorker(page, null)
  await expect(page.locator('textarea').first()).toBeVisible()
  await expect(banner(page)).toHaveCount(0)
  const nav = page.getByRole('navigation', { name: 'Navegação', exact: true })
  const row = nav.getByTestId('project-session').filter({ hasText: 'Explique a estrutura do projeto' })
  await expect(row.getByTestId('row-worker').first()).toHaveAttribute('title', 'Worker de orquestração')
  await expect(row.first()).not.toContainText('Não lida')
})

test('a contagem anda com o relógio e, com o prazo no passado, para em 0:00', async ({ page }) => {
  await page.clock.install({ time: new Date('2026-12-09T12:00:00Z') })
  const base = Math.floor(new Date('2026-12-09T12:00:00Z').getTime() / 1000)
  await stageWorker(page, lifetime({ autoReleaseAt: base + 100 }))
  const text = banner(page).getByTestId('worker-lifetime-text')
  await expect(text).toContainText('fecha em 1:40')
  await page.clock.runFor(30_000)
  await expect(text).toContainText('fecha em 1:10')
  await expect(page.getByTestId('worker-lifetime-progress')).toHaveAttribute('aria-valuenow', '42')
  await page.clock.runFor(200_000)
  await expect(text).toContainText('fecha em 0:00')
  await expect(text).not.toContainText('-')
  await expect(page.getByTestId('worker-lifetime-progress')).toHaveAttribute('aria-valuenow', '100')
})

test('um prazo que já passou antes de abrir a conversa mostra 0:00, nunca negativo', async ({ page }) => {
  await stageWorker(page, lifetime({ autoReleaseAt: Math.floor(Date.now() / 1000) - 500 }))
  await expect(banner(page).getByTestId('worker-lifetime-text')).toHaveText(/fecha em 0:00$/)
})

test('o worker ocioso e não lido não entra no contador "aguardando você", ao contrário de uma conversa comum', async ({ page }) => {
  const nav = page.getByRole('navigation', { name: 'Navegação', exact: true })
  // Control: the same unread, idle conversation, not a worker, asks for the person.
  await stageWorker(page, null, { state: 'idle', unread: true, role: null })
  await expect(page.getByTestId('inbox-count')).toHaveCount(1)
})

test('o worker ocioso e não lido não pede a pessoa: sem contador na caixa de entrada', async ({ page }) => {
  const nav = page.getByRole('navigation', { name: 'Navegação', exact: true })
  await stageWorker(page, lifetime(), { state: 'idle', unread: true })
  await expect(banner(page)).toBeVisible()
  await expect(nav.getByTestId('project-session').filter({ hasText: 'Explique a estrutura do projeto' }).first()).toBeVisible()
  await expect(page.getByTestId('inbox-count')).toHaveCount(0)
})

test('uma conversa comum não ganha a marca de worker na barra lateral', async ({ page }) => {
  await stageWorker(page, null)
  const nav = page.getByRole('navigation', { name: 'Navegação', exact: true })
  await expect(nav.getByTestId('project-session').filter({ hasText: 'Liste as tarefas' }).first()).toBeVisible()
  await expect(nav.getByTestId('row-worker')).toHaveCount(1)
})

test('a 800 px, nos temas Maestro e Dracula, a faixa com título longo não empurra o cabeçalho nem a conversa para fora', async ({ page }) => {
  await page.setViewportSize({ width: 800, height: 740 })
  const title = 'coordenador'.repeat(25)
  await stageWorker(page, lifetime({ coordinatorSessionId: '00000000-0000-0000-0000-000000000001', coordinatorTitle: title, autoReleaseAt: Math.floor(Date.now() / 1000) + 90 }))
  for (const theme of [null, 'dracula']) {
    await page.evaluate((t) => { if (t) document.documentElement.setAttribute('data-theme', t); else document.documentElement.removeAttribute('data-theme') }, theme)
    const box = (await banner(page).boundingBox())!
    expect(box.x).toBeGreaterThanOrEqual(0)
    expect(box.x + box.width).toBeLessThanOrEqual(800)
    for (const test of ['worker-lifetime-keep', 'worker-lifetime-progress']) {
      const b = (await page.getByTestId(test).boundingBox())!
      expect(b.x + b.width).toBeLessThanOrEqual(800)
    }
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
    await expect(page.locator('textarea').first()).toBeInViewport()
    expect(box.y).toBeGreaterThanOrEqual(0)
  }
})
