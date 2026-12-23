import type { Page } from '@playwright/test'
import { expect, openSeededSession, test } from './fixtures'

// The seeded conversations are all closed. The session lists that reach the page are patched on the way in
// (nothing is written to the server): one works in the background, one has crons, one looks stalled and one runs a
// command for a long time.
const BACKGROUND = 'Liste as tarefas pendentes'
const CRONS = 'Resuma o último commit'
const STALLED = 'Explique a estrutura do projeto'
const LONG_TOOL = 'Investigue o módulo de pagamentos'

const minutesAgo = (minutes: number) => Date.now() / 1000 - minutes * 60

function patch(session: Record<string, unknown>) {
  const working = { state: 'running', finished: false, finished_at: null }
  if (session.title === BACKGROUND) {
    Object.assign(session, working, {
      state: 'idle', display_state: 'background', subagents_running: true,
      background_items: [
        { kind: 'command', label: 'pnpm dev', since: minutesAgo(12) },
        { kind: 'subagent', label: 'Explorar o backend', since: minutesAgo(3) },
      ],
    })
  }
  if (session.title === CRONS) {
    Object.assign(session, {
      crons: [
        { id: 'c1', schedule: '*/5 * * * *', recurring: true, prompt: 'Confira a CI' },
        { id: 'c2', schedule: '0 9 * * *', recurring: true, prompt: 'Resuma o dia' },
      ],
    })
  }
  if (session.title === STALLED) {
    Object.assign(session, working, { display_state: 'running', stalled_since: minutesAgo(7) })
  }
  if (session.title === LONG_TOOL) {
    Object.assign(session, working, {
      display_state: 'running', long_tool: { label: 'pytest backend/tests', since: minutesAgo(14) },
    })
  }
}

async function patchSessions(page: Page) {
  await page.route(/\/api\/(projects\/\d+\/)?sessions(\?.*)?$/, async (route) => {
    if (route.request().method() !== 'GET') return route.continue()
    const response = await route.fetch()
    const sessions = (await response.json()) as Record<string, unknown>[]
    sessions.forEach(patch)
    await route.fulfill({ response, json: sessions })
  })
}

// A list request may still be in the handler when the page closes; that must not fail the test.
test.afterEach(async ({ page }) => {
  await page.unrouteAll({ behavior: 'ignoreErrors' })
})

const rows = (page: Page) => page.getByTestId('conversation-row')
const row = (page: Page, title: string) => rows(page).filter({ hasText: title })

test('a lista mostra segundo plano, agendamentos, comando longo e sessão parada', async ({ page }) => {
  await patchSessions(page)
  await page.goto('/sessions')

  const background = row(page, BACKGROUND)
  await expect(background.getByTestId('row-attention')).toHaveAttribute('data-kind', 'background')
  await expect(background.getByTestId('row-attention')).toHaveText(/^1 comando, 1 ajudante, desde \d\d:\d\d$/)

  const crons = row(page, CRONS).getByTestId('cron-badge')
  await expect(crons).toHaveText('2 agendamentos')
  await expect(crons).toHaveAttribute('title', '*/5 * * * *, Confira a CI\n0 9 * * *, Resuma o dia')

  const stalled = row(page, STALLED).getByTestId('row-attention')
  await expect(stalled).toHaveAttribute('data-kind', 'stalled')
  await expect(stalled).toHaveText(/Parece parada, \d+ min/)

  const long = row(page, LONG_TOOL).getByTestId('row-attention')
  await expect(long).toHaveAttribute('data-kind', 'long_tool')
  await expect(long).toHaveText(/Comando há 1\d min, pytest backend\/tests/)

  // "Em execução" counts the background work along with the running ones.
  await page.locator('[data-test="conversations-chip"][data-state="em-execucao"]').click()
  await expect(row(page, BACKGROUND)).toBeVisible()
  await expect(row(page, STALLED)).toBeVisible()
  await expect(row(page, CRONS)).toHaveCount(0)
})

test('a conversa parada avisa acima do campo de mensagem e oferece interromper', async ({ page }) => {
  await patchSessions(page)
  await openSeededSession(page, STALLED)
  const notice = page.getByTestId('stalled-notice')
  await expect(notice).toBeVisible()
  await expect(notice).toHaveAttribute('role', 'status')
  await expect(notice).toContainText('Parece parada')
  await expect(page.getByTestId('stalled-interrupt')).toBeEnabled()
})

test('a conversa sem sinal de parada não mostra o aviso', async ({ page }) => {
  await patchSessions(page)
  await openSeededSession(page, LONG_TOOL)
  await expect(page.getByTestId('conversation-thread').or(page.locator('main'))).toBeVisible()
  await expect(page.getByTestId('stalled-notice')).toHaveCount(0)
})
