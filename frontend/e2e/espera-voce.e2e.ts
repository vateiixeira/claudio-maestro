import type { Page } from '@playwright/test'
import { expect, test } from './fixtures'

// "Espera você" is one count in the whole app. The seeded conversations are all closed and read, so the lists that reach the page
// are patched on the way in (nothing is written to the server): two ask for something, one has news, and the others only stopped,
// one of them with a step of the person's before closing.
const ASKS = 'Liste as tarefas pendentes'
const FAILED = 'Como configuro a jornada do funil?'
const UNREAD = 'Resuma o último commit'
const STEP = 'Investigue o módulo de pagamentos'
const WAITING = 3

async function patchSessions(page: Page) {
  await page.route(/\/api\/projects\/\d+\/sessions(\?.*)?$/, async (route) => {
    const response = await route.fetch()
    const sessions = (await response.json()) as Record<string, unknown>[]
    for (const session of sessions) {
      if (session.title === ASKS) Object.assign(session, { display_state: 'waiting', state: 'awaiting_decision', awaiting_decision: true, pending_kind: 'question' })
      if (session.title === FAILED) Object.assign(session, { display_state: 'waiting', state: 'error' })
      if (session.title === UNREAD) Object.assign(session, { display_state: 'waiting', unread: true })
      if (session.title === STEP) Object.assign(session, { display_state: 'waiting', closure_verdict: 'user_action' })
    }
    await route.fulfill({ response, json: sessions })
  })
}
const number = async (page: Page, selector: string) => Number((await page.locator(selector).first().innerText()).match(/\d+/)?.[0] ?? 0)

for (const width of [1440, 390]) {
  test(`"Espera você" mostra o mesmo número em todas as telas, em ${width} px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    await patchSessions(page)

    await page.goto('/inicio')
    await expect(page.getByTestId('start-headline')).toHaveText(`${WAITING} conversas esperam você`)
    await expect(page.getByTestId('start-waiting-count')).toHaveText(String(WAITING))
    await expect(page.getByTestId('start-waiting')).toHaveCount(WAITING)
    await expect(page.getByTestId('inbox-count').first()).toHaveText(String(WAITING))
    await expect(page).toHaveTitle(`(${WAITING}) Cláudio Maestro`)
    if (width === 1440) await expect(page.locator('[data-test="sidebar-filter"][data-filter="waiting"]')).toHaveAccessibleName(`${WAITING} conversas abertas esperam você`)
    const answered = await number(page, '[data-test="start-answered-count"]')

    await page.goto('/inbox')
    await expect(page.locator('[data-test="inbox-tab"][data-tab="pede-voce"]')).toHaveText(new RegExp(`Espera você\\s*${WAITING}`))
    await expect(page.getByRole('listbox').getByRole('option')).toHaveCount(WAITING)

    await page.goto('/dashboard')
    await expect(page.getByTestId('figure-waiting')).toHaveText(new RegExp(`${WAITING}\\s*Espera você`))

    await page.goto('/sessions?estado=espera-voce')
    await expect(page.locator('[data-test="conversations-chip"][data-state="espera-voce"]')).toHaveText(new RegExp(`Espera você\\s*${WAITING}`))
    await expect(page.getByTestId('conversation-row')).toHaveCount(WAITING)
    expect(await number(page, '[data-test="conversations-chip"][data-state="ja-responderam"]')).toBe(answered)
  })
}

test('"Passo seu para fechar" aparece, sem a fermata nem o nome de quem espera você', async ({ page }) => {
  await patchSessions(page)
  await page.goto('/sessions?estado=ja-responderam')
  const row = page.getByTestId('conversation-row').filter({ hasText: STEP })
  await expect(row.getByTestId('closure-badge')).toHaveText('Passo seu para fechar')
  await expect(row.getByTestId('waiting-reason')).toHaveText('Já respondeu')
  await expect(row.locator('[data-shape="rest"]')).toBeVisible()
  await expect(row.locator('[data-shape="fermata"]')).toHaveCount(0)
})

test('em 390 px os textos de exemplo das buscas cabem inteiros', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  for (const [path, field] of [['/inbox', 'inbox-search'], ['/sessions', 'conversations-search'], ['/projects', 'project-search'], ['/projects/1?visao=git', 'git-repo-search'], ['/projects/1?visao=conversas', 'conversation-search']] as const) {
    await page.goto(path)
    const input = page.getByTestId(field)
    await expect(input).toBeVisible()
    const spare = await input.evaluate((el: HTMLInputElement) => {
      const style = getComputedStyle(el)
      const pen = document.createElement('canvas').getContext('2d')!
      pen.font = `${style.fontWeight} ${style.fontSize} ${style.fontFamily}`
      return el.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight) - pen.measureText(el.placeholder).width
    })
    expect(spare, path).toBeGreaterThanOrEqual(0)
  }
})

test('no Início, uma linha com motivo, selo, projeto e hora não sai da coluna', async ({ page }) => {
  await page.route(/\/api\/projects\/\d+\/sessions(\?.*)?$/, async (route) => {
    const response = await route.fetch()
    const sessions = await response.json() as Array<Record<string, unknown>>
    for (const session of sessions) Object.assign(session, { display_state: 'waiting', unread: true, closure_verdict: 'incomplete', last_activity_at: Date.now() / 1000 - 37 * 60 })
    await route.fulfill({ response, json: sessions })
  })
  for (const width of [1440, 1280, 1024, 768, 390]) {
    await page.setViewportSize({ width, height: 900 })
    await page.goto('/inicio')
    const row = page.getByTestId('start-waiting').filter({ has: page.getByTestId('closure-badge') }).first()
    await expect(row.getByTestId('closure-badge')).toBeVisible()
    expect(await row.evaluate((el) => {
      const edge = el.getBoundingClientRect().right
      return Math.max(...[...el.querySelectorAll('*')].map((child) => child.getBoundingClientRect().right - edge))
    }), `sobra em ${width} px`).toBeLessThanOrEqual(0.5)
    // Nor do the head of a column and the hours of the day run over each other.
    expect(await page.locator('main').evaluate((main) => {
      const over: string[] = []
      for (const link of main.querySelectorAll('section h2 ~ a')) {
        if (link.getBoundingClientRect().right > link.closest('section')!.getBoundingClientRect().right + 0.5) over.push(link.textContent!)
      }
      const hours = [...main.querySelectorAll('[data-test="day-score"] h2 + div > span')].map((el) => el.getBoundingClientRect()).filter((r) => r.width)
      hours.forEach((r, i) => { if (i && r.left < hours[i - 1]!.right) over.push(`hora ${i}`) })
      return over
    }), `sobreposição em ${width} px`).toEqual([])
  }
})

test('a qualquer hora do dia, as horas da Pauta de hoje não encostam umas nas outras', async ({ page }) => {
  let now = new Date()
  await page.route(/\/api\/projects\/\d+\/sessions(\?.*)?$/, async (route) => {
    const response = await route.fetch()
    const sessions = await response.json() as Array<Record<string, unknown>>
    const opened = new Date(now).setHours(8, 5, 0, 0) / 1000
    for (const session of sessions) Object.assign(session, { created_at: opened, last_activity_at: now.getTime() / 1000 })
    await route.fulfill({ response, json: sessions })
  })
  await page.setViewportSize({ width: 1024, height: 900 })
  for (const [hour, minute] of [[9, 40], [11, 10], [12, 20], [13, 50], [16, 5], [19, 30], [23, 45]] as const) {
    now = new Date()
    now.setHours(hour, minute, 0, 0)
    await page.clock.setFixedTime(now)
    await page.goto('/inicio')
    const clock = page.locator('[data-test="day-score"] h2 + div')
    await expect(clock).toContainText(/\d\d:\d\d/)
    const gaps = await clock.evaluate((el) => {
      const labels = [...el.children].map((child) => child.getBoundingClientRect()).filter((r) => r.width)
      return labels.slice(1).map((r, i) => r.left - labels[i]!.right)
    })
    expect(Math.min(...gaps), `${hour}:${minute}`).toBeGreaterThan(0)
  }
})
