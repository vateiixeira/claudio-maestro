import type { Page } from '@playwright/test'
import { expect, test } from './fixtures'

// The seeded server coordinates nothing, so the orchestration is staged like in `orchestration-dock.e2e.ts`: the listings
// mark the seeded conversation as a coordinator, the snapshot of the conversation gets a card of the mail of agents and
// the dock route answers a timeline. The history items carry `at`, so the lines of the timeline land between them.

const NOW = 1_790_000_000
const CARD = [
  '[Correio] 2 mensagens',
  '',
  'Relato de Migrar o banco: terminei as migrations e rodei os testes, tudo verde.',
].join('\n')

// A list still being read when the page closes is not an error of the test.
test.afterEach(({ page }) => page.unrouteAll({ behavior: 'ignoreErrors' }))

async function stage(page: Page, options: { role?: 'coordinator' | null; timeline?: (workerId: string) => unknown[]; origin?: Record<string, unknown> } = {}) {
  await page.routeWebSocket(/\/ws$/, () => {})
  const sessions = await page.request.get('/api/sessions', { headers: { 'X-Maestro': '1' } }).then((r) => r.json()) as Array<{ session_id: string; title: string }>
  const sessionId = sessions.find((s) => s.title === 'Explique a estrutura do projeto')!.session_id
  const worker = sessions.find((s) => s.session_id !== sessionId)!
  await page.route(/\/api\/(projects\/\d+\/)?sessions(\?.*)?$/, async (route) => {
    if (route.request().method() !== 'GET') return route.fallback()
    const response = await route.fetch()
    const list = await response.json() as Array<Record<string, unknown>>
    const role = options.role === undefined ? 'coordinator' : options.role
    await route.fulfill({ response, json: list.map((s) => (s.session_id === sessionId ? { ...s, orchestration_role: role } : s)) })
  })
  await page.route(new RegExp(`/api/sessions/${sessionId}$`), async (route) => {
    if (route.request().method() !== 'GET') return route.fallback()
    const response = await route.fetch()
    const snapshot = await response.json() as Record<string, unknown>
    const text = (id: string, body: string, at: number) => ({ type: 'text', id, text: body, streaming: false, parent_tool_use_id: null, at })
    await route.fulfill({
      response,
      json: {
        ...snapshot,
        state: 'idle',
        items: [
          { type: 'user', id: 'u1', text: 'Comece as tarefas', at: NOW },
          text('t1', 'Vou iniciar o worker.', NOW + 10),
          {
            type: 'user', id: 'u2', text: CARD, at: NOW + 100,
            origin: options.origin ?? {
              kind: 'orchestration', pointer: false,
              messages: [
                { id: 'm1', from: 'dispatch:ctx_1', type: 'worker_done', priority: 'normal', subject: 'Migrations prontas', first_line: 'terminei as migrations' },
                { id: 'm2', from: 'run:r1', type: 'status', priority: 'normal', subject: 'Andamento', first_line: 'Metade pronta' },
              ],
            },
          },
          text('t2', 'Recebi o relato do worker.', NOW + 110),
        ],
      },
    })
  })
  await page.route(`**/api/orchestration/sessions/${sessionId}/coordinator`, (route) =>
    route.fulfill({
      json: {
        rows: [{
          dispatchId: 'ctx_1', taskId: 'task-1', title: 'Migrar o banco', dispatchStatus: 'dispatched', workerState: 'ready', presence: 'working',
          sessionId: worker.session_id, agent: 'claude', progressNote: null,
          progressUpdatedAt: null, dispatchedAt: NOW + 20, questionOpen: false, approvalsOpen: 0, failedAt: null, lastFailure: null,
        }],
        approvals: [],
        timeline: options.timeline?.(worker.session_id) ?? [],
      },
    }))
  await page.goto(`/sessions/${sessionId}`)
  return { sessionId, workerId: worker.session_id }
}

test('o correio de agente é uma linha compacta que expande o cartão inteiro', async ({ page }) => {
  await stage(page)
  const row = page.getByTestId('agent-mail-row')
  await expect(row).toBeVisible()
  // The row is not a bubble of the person.
  await expect(page.getByTestId('user-message-card')).toHaveCount(1)
  await expect(row.getByTestId('agent-mail-message')).toHaveCount(2)
  await expect(row.getByTestId('agent-mail-message').nth(0)).toContainText('Migrar o banco')
  await expect(row.getByTestId('agent-mail-message').nth(0)).toContainText('Relato')
  await expect(row.getByTestId('agent-mail-message').nth(0)).toContainText('Migrations prontas')
  await expect(row.getByTestId('agent-mail-message').nth(1)).toContainText('Quem coordena')
  await expect(row.getByTestId('agent-mail-text')).toHaveCount(0)

  await row.getByTestId('agent-mail-toggle').click()
  await expect(row.getByTestId('agent-mail-text')).toContainText('tudo verde')
  await row.getByTestId('agent-mail-toggle').click()
  await expect(row.getByTestId('agent-mail-text')).toHaveCount(0)
})

test('"Ajudante começou" entra no turno certo e o "Abrir" leva à conversa do worker', async ({ page }) => {
  const staged = await stage(page, {
    timeline: (workerId) => [{ kind: 'start', at: NOW + 20, dispatchId: 'ctx_1', title: 'Migrar o banco', workerSessionId: workerId, followUp: false }],
  })
  const line = page.getByTestId('orchestration-timeline-row')
  await expect(line).toHaveCount(1)
  await expect(line).toContainText('Ajudante começou, Migrar o banco')
  // It is in the first turn, after the reply it follows and before the card of the second turn.
  const firstTurn = page.getByTestId('turn').nth(0)
  await expect(firstTurn.getByTestId('orchestration-timeline-row')).toHaveCount(1)
  await expect(page.getByTestId('turn').nth(1).getByTestId('orchestration-timeline-row')).toHaveCount(0)
  await line.getByTestId('orchestration-timeline-open').click()
  await expect(page).toHaveURL(new RegExp(`/sessions/${staged.workerId}$`))
})

test('uma aprovação respondida pelo coordenador mostra o motivo, e sem papel de coordenador não há linha do tempo', async ({ page }) => {
  await stage(page, {
    timeline: () => [
      { kind: 'approval', at: NOW + 105, approvalId: 'a1', title: 'Permitir Bash?', taskTitle: 'Limpar a pasta', decision: 'allow', by: 'coordinator', reason: 'Só apaga o build' },
    ],
  })
  const line = page.getByTestId('orchestration-timeline-row')
  await expect(line).toContainText('Quem coordena permitiu Bash para Limpar a pasta')
  await expect(line).toContainText('Motivo: Só apaga o build')
  // After the card (at 100), inside the second turn.
  await expect(page.getByTestId('turn').nth(1).getByTestId('orchestration-timeline-row')).toHaveCount(1)
})

test('fora da conversa do coordenador o correio aparece e a linha do tempo não', async ({ page }) => {
  await stage(page, { role: null, timeline: () => [{ kind: 'start', at: NOW + 20, dispatchId: 'ctx_1', title: 'Migrar o banco', workerSessionId: null, followUp: false }] })
  await expect(page.getByTestId('agent-mail-row')).toBeVisible()
  await expect(page.getByTestId('orchestration-timeline-row')).toHaveCount(0)
})

const mailOf = (count: number, from = 'run:r1') => ({
  kind: 'orchestration', pointer: false,
  messages: Array.from({ length: count }, (_, i) => ({ id: `m${i}`, from, type: 'status', priority: 'normal', subject: `Assunto ${i + 1}`, first_line: `linha ${i + 1}` })),
})

test('um lote de 7 mensagens mostra 5 linhas, "+2" e "7 mensagens"', async ({ page }) => {
  await stage(page, { origin: mailOf(7) })
  const row = page.getByTestId('agent-mail-row')
  await expect(row.getByTestId('agent-mail-message')).toHaveCount(5)
  await expect(row.getByTestId('agent-mail-more')).toHaveText('Mais 2, 7 mensagens ao todo')
  await expect(row.getByTestId('agent-mail-pointer')).toHaveCount(0)
})

test('o apontador de mensagem grande aparece, e um remetente sem Task conhecida mostra o id', async ({ page }) => {
  await stage(page, { origin: { ...mailOf(1, 'dispatch:ctx_zzz'), pointer: true } })
  const row = page.getByTestId('agent-mail-row')
  await expect(row.getByTestId('agent-mail-pointer')).toHaveText('Mensagem grande demais para aparecer aqui: o agente lê inteira')
  await expect(row.getByTestId('agent-mail-sender')).toContainText('ctx_zzz')
  await expect(row.getByTestId('agent-mail-type')).toHaveText('Status')
})

test('as frases das aprovações e o Follow-up', async ({ page }) => {
  await stage(page, {
    timeline: (workerId) => [
      { kind: 'start', at: NOW + 20, dispatchId: 'ctx_1', title: 'Migrar o banco', workerSessionId: workerId, followUp: true },
      { kind: 'approval', at: NOW + 30, approvalId: 'a1', title: 'Permitir Bash?', taskTitle: 'Migrar o banco', decision: 'allow', by: 'person', reason: null },
      { kind: 'approval', at: NOW + 40, approvalId: 'a2', title: 'Permitir Edit?', taskTitle: 'Migrar o banco', decision: 'deny', by: 'coordinator', reason: 'Fora do escopo' },
      { kind: 'approval', at: NOW + 50, approvalId: 'a3', title: 'Permitir Write?', taskTitle: 'Migrar o banco', decision: null, by: 'worker_chat', reason: null },
      { kind: 'approval', at: NOW + 60, approvalId: 'a4', title: 'Permitir Read?', taskTitle: 'Migrar o banco', decision: null, by: 'worker_ended', reason: null },
    ],
  })
  const lines = page.getByTestId('orchestration-timeline-row')
  await expect(lines).toHaveCount(5)
  await expect(lines.nth(0)).toContainText('Novo pedido ao ajudante, Migrar o banco')
  await expect(lines.nth(1)).toHaveText(/^Você permitiu Bash para Migrar o banco$/)
  await expect(lines.nth(2)).toContainText('Quem coordena negou Edit para Migrar o banco')
  await expect(lines.nth(2)).toContainText('Motivo: Fora do escopo')
  await expect(lines.nth(3)).toContainText('Write para Migrar o banco respondido na conversa do ajudante')
  await expect(lines.nth(4)).toContainText('Read para Migrar o banco fechado: o ajudante terminou')
  await expect(lines.nth(1)).not.toContainText('Permitir')
})

test('uma conversa sem orquestração continua com o balão normal', async ({ page }) => {
  await page.routeWebSocket(/\/ws$/, () => {})
  await page.goto('/inbox')
  await page.getByText('Explique a estrutura do projeto').first().click()
  await expect(page.getByTestId('user-message-card').first()).toBeVisible()
  await expect(page.getByTestId('agent-mail-row')).toHaveCount(0)
  await expect(page.getByTestId('orchestration-timeline-row')).toHaveCount(0)
})

test('a 800 px, nos temas Maestro e Dracula, o correio e os registros cortam o texto longo sem rolagem horizontal', async ({ page }) => {
  await page.setViewportSize({ width: 800, height: 740 })
  const long = 'palavra'.repeat(30)
  await stage(page, {
    origin: { kind: 'orchestration', pointer: true, messages: [{ id: 'm1', from: 'dispatch:ctx_1', type: 'worker_done', priority: 'normal', subject: `Assunto ${long}`, first_line: long }] },
    timeline: (workerId) => [
      { kind: 'start', at: NOW + 20, dispatchId: 'ctx_1', title: `Migrar ${long}`, workerSessionId: workerId, followUp: false },
      { kind: 'approval', at: NOW + 105, approvalId: 'a1', title: 'Permitir Bash?', taskTitle: 'X', decision: 'deny', by: 'coordinator', reason: long },
    ],
  })
  for (const theme of [null, 'dracula']) {
    await page.evaluate((t) => { if (t) document.documentElement.setAttribute('data-theme', t); else document.documentElement.removeAttribute('data-theme') }, theme)
    for (const id of ['agent-mail-row', 'orchestration-timeline-row']) {
      for (const node of await page.getByTestId(id).all()) {
        const box = (await node.boundingBox())!
        expect(box.x).toBeGreaterThanOrEqual(0)
        expect(box.x + box.width).toBeLessThanOrEqual(800)
      }
    }
    await page.getByTestId('agent-mail-toggle').click()
    await expect(page.getByTestId('agent-mail-text')).toBeVisible()
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
    await page.getByTestId('agent-mail-toggle').click()
  }
})
