import type { Page } from '@playwright/test'
import { expect, test } from './fixtures'

// The lists of each project that reach the page are patched on the way in (nothing is written to the server): one
// conversation runs, two have news you have not seen. The backend is shared by the whole suite, and an earlier spec may
// leave another conversation running or with unseen news, so the checks count from the chip and not from fixed numbers.
const RUNNING = 'Liste as tarefas pendentes'
const UNREAD = ['Explique a estrutura do projeto', 'Resuma o último commit']
const QUIET = 'Como configuro a jornada do funil?'

async function patchSessions(page: Page) {
  await page.route(/\/api\/projects\/\d+\/sessions(\?.*)?$/, async (route) => {
    const response = await route.fetch()
    const sessions = (await response.json()) as Record<string, unknown>[]
    for (const session of sessions) {
      if (session.title === RUNNING) Object.assign(session, { display_state: 'running', state: 'running' })
      if (UNREAD.includes(session.title as string)) Object.assign(session, { display_state: 'waiting', unread: true })
    }
    await route.fulfill({ response, json: sessions })
  })
}

const sidebar = (page: Page) => page.getByRole('complementary', { name: 'Bots e conversas' })
const rows = (page: Page) => sidebar(page).getByTestId('project-session')
const chip = (page: Page, filter: string) => sidebar(page).locator(`[data-test="sidebar-filter"][data-filter="${filter}"]`)

/** The number at the start of the chip, read once its label has settled. */
async function chipCount(page: Page, filter: string, label: RegExp): Promise<number> {
  await expect(chip(page, filter)).toHaveAccessibleName(label)
  return Number.parseInt((await chip(page, filter).getAttribute('aria-label'))!, 10)
}

// A list request may still be in the handler when the page closes; that must not fail the test.
test.afterEach(async ({ page }) => {
  await page.unrouteAll({ behavior: 'ignoreErrors' })
})

test('ligar e desligar "espera você" muda as conversas do menu', async ({ page }) => {
  await patchSessions(page)
  await page.goto('/inicio')
  const waiting = await chipCount(page, 'waiting', /^\d+ conversas? abertas? esperam? você$/)
  expect(waiting).toBeGreaterThanOrEqual(UNREAD.length)
  await expect(chip(page, 'waiting')).toHaveAttribute('aria-pressed', 'false')
  await expect(rows(page).filter({ hasText: QUIET })).toBeVisible()
  const all = await rows(page).count()

  await chip(page, 'waiting').click()
  await expect(chip(page, 'waiting')).toHaveAttribute('aria-pressed', 'true')
  await expect(rows(page)).toHaveCount(waiting)
  for (const title of UNREAD) await expect(rows(page).filter({ hasText: title })).toBeVisible()
  await expect(rows(page).filter({ hasText: QUIET })).toHaveCount(0)
  await expect(rows(page).filter({ hasText: RUNNING })).toHaveCount(0)

  // Clicking the chip again turns the filter off and the whole list comes back.
  await chip(page, 'waiting').click()
  await expect(chip(page, 'waiting')).toHaveAttribute('aria-pressed', 'false')
  await expect(rows(page)).toHaveCount(all)
  await expect(rows(page).filter({ hasText: QUIET })).toBeVisible()
})

test('ligar e desligar "rodando" muda as conversas do menu, e um filtro troca pelo outro', async ({ page }) => {
  await patchSessions(page)
  await page.goto('/inicio')
  const running = await chipCount(page, 'running', /^\d+ rodando$/)
  const waiting = await chipCount(page, 'waiting', /^\d+ conversas? abertas? esperam? você$/)
  const all = await rows(page).count()

  await chip(page, 'running').click()
  await expect(chip(page, 'running')).toHaveAttribute('aria-pressed', 'true')
  await expect(rows(page)).toHaveCount(running)
  await expect(rows(page).filter({ hasText: RUNNING })).toHaveCount(1)
  for (const title of [QUIET, ...UNREAD]) await expect(rows(page).filter({ hasText: title })).toHaveCount(0)

  // Only one filter is on at a time.
  await chip(page, 'waiting').click()
  await expect(chip(page, 'running')).toHaveAttribute('aria-pressed', 'false')
  await expect(chip(page, 'waiting')).toHaveAttribute('aria-pressed', 'true')
  await expect(rows(page)).toHaveCount(waiting)
  for (const title of UNREAD) await expect(rows(page).filter({ hasText: title })).toBeVisible()
  await expect(rows(page).filter({ hasText: RUNNING })).toHaveCount(0)

  await chip(page, 'waiting').click()
  await expect(rows(page)).toHaveCount(all)
})
