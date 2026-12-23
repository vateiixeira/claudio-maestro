import { randomUUID } from 'node:crypto'
import type { Locator, Page } from '@playwright/test'
import { seedAutomationChat } from './automations-support'
import { createBot, headers, remove, type Bot } from './bots-items-support'
import { expect, test } from './fixtures'

const warning = 'Não vai disparar: o GitHub não está conectado neste computador'

async function expectCompactContent(page: Page) {
  const main = page.getByRole('main', { includeHidden: true })
  const viewport = page.viewportSize()!
  await expect.poll(async () => (await main.boundingBox())?.width ?? 0, {
    message: 'O conteúdo deve ocupar quase toda a largura da tela estreita',
  }).toBeGreaterThanOrEqual(viewport.width * 0.9)
}

async function expectInViewport(control: Locator) {
  await control.scrollIntoViewIfNeeded()
  await expect(control).toBeInViewport({ ratio: 0.99 })
}

async function setGitHub(page: Page, baseURL: string | undefined, status: 'signed-in' | 'signed-out' | 'missing' | 'unread') {
  const response = await page.request.post('/api/e2e/github', { headers: headers(baseURL), data: { status } })
  expect(response.ok(), await response.text()).toBeTruthy()
  expect(await response.json()).toEqual({ status })
}

async function createGitHubAutomation(page: Page, baseURL: string | undefined, bot: Bot) {
  const response = await page.request.post('/api/automations', {
    headers: headers(baseURL),
    data: {
      name: 'Acompanhar PR e workflow',
      prompt: 'Revise o resultado',
      bot: { botId: bot.id, runsIn: 'chat' },
      on: ['github.comment subject=exemplo/loja-demo#42', 'github.workflow_finished run=123 in=exemplo/loja-demo'],
    },
  })
  expect(response.status(), await response.text()).toBe(201)
  const { automation } = await response.json() as { automation: { id: string; name: string } }
  return automation
}

test.afterEach(async ({ page, baseURL }) => {
  // A autenticação simulada é compartilhada por todos os bots do servidor.
  await setGitHub(page, baseURL, 'signed-out')
})

test('a oferta do GitHub no chat pode ser copiada, rechecada e avisar o bot uma vez', async ({ page, baseURL, context }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await context.grantPermissions(['clipboard-read', 'clipboard-write'])
  await setGitHub(page, baseURL, 'signed-out')
  const bot = await createBot(page, baseURL, 'Bot Oferta GitHub')
  try {
    await seedAutomationChat(page, baseURL, {
      sessionId: bot.chat_session_id,
      id: `connector-offer:${randomUUID()}`,
      text: 'GitHub',
      payload: { presentation: 'connector-offer', connectedAtOffer: false },
    })

    await page.goto(`/bots/${bot.id}`)
    const offer = page.getByTestId('github-offer')
    const status = offer.getByTestId('github-status')
    const notify = offer.getByRole('button', { name: 'Avisar o bot', exact: true })
    const copy = offer.getByRole('button', { name: 'Copiar comando' })
    const recheck = offer.getByRole('button', { name: 'Verificar de novo' })
    await expect(offer.getByText('GitHub', { exact: true })).toBeVisible()
    await expect(status).toHaveText('Entre no GitHub pelo terminal deste computador.')
    await expect(notify).toHaveCount(0)
    await expect(offer.getByText('gh auth login', { exact: true })).toBeVisible()
    await expectCompactContent(page)
    await expectInViewport(offer)
    await expectInViewport(recheck)
    await expectInViewport(copy)
    await copy.click()
    await expect(offer.getByText('Comando copiado')).toBeVisible()
    await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe('gh auth login')

    await setGitHub(page, baseURL, 'signed-in')
    await recheck.click()
    await expect(status).toHaveText('Conectado como @ana-demo')
    await expect(copy).toHaveCount(0)
    await expectInViewport(notify)
    await notify.click()
    const notified = offer.getByRole('button', { name: 'Bot avisado' })
    await expect(notified).toBeDisabled()
    const message = 'I signed in to GitHub (gh) now.'
    const ownerMessage = page.getByTestId('user-message').filter({ hasText: /^I signed in to GitHub \(gh\) now\.$/ })
    const turn = page.getByRole('region', { name: /^Pedido \d+$/ }).filter({ has: ownerMessage })
    // O cliente falso também ecoa as notas de primeira execução no corpo Markdown.
    const reply = turn.locator('.markdown').filter({ hasText: /^Resposta de teste:/ })
    await expect(ownerMessage).toHaveCount(1)
    await expect(reply).toBeVisible()
    await expect(reply).toContainText(message)

    await page.reload()
    await expect(status).toHaveText('Conectado como @ana-demo')
    await expect(notified).toBeDisabled()
    await expect(notify).toHaveCount(0)
    await expect(ownerMessage).toHaveCount(1)
    await expect(reply).toBeVisible()
    await expect(reply).toContainText(message)
    await expectCompactContent(page)
    await expectInViewport(notified)

    const menu = page.getByRole('button', { name: 'Abrir navegação', exact: true })
    const navigation = page.getByRole('dialog', { name: 'Mais', exact: true })
    await expectInViewport(menu)
    await menu.click()
    await expect(navigation).toBeVisible()
    await expect(navigation.getByRole('link', { name: 'Início', exact: true })).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(navigation).toHaveCount(0)
    await expect(menu).toBeFocused()
    await expect(page.getByRole('combobox', { name: 'Mensagem', exact: true })).toBeInViewport({ ratio: 0.99 })
  } finally {
    await remove(page, baseURL, bot.id)
  }
})

test('os ajustes do bot mostram os estados do GitHub e abrem a lista filtrada', async ({ page, baseURL }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await setGitHub(page, baseURL, 'signed-in')
  const bot = await createBot(page, baseURL, 'Bot Ajustes GitHub')
  try {
    const automation = await createGitHubAutomation(page, baseURL, bot)
    await page.goto(`/bots/${bot.id}?panel=settings`)
    const drawer = page.getByRole('dialog', { name: bot.name })
    const settings = drawer.getByTestId('github-settings')
    const status = settings.getByTestId('github-status')
    await expect(drawer.getByRole('heading', { name: 'GitHub', exact: true })).toBeVisible()
    await expect(status).toHaveText('Conectado como @ana-demo')
    await expect(settings.getByTestId('github-watching')).toHaveText('Em acompanhamento, 0 PRs, 0 issues, 1 execução')
    await expect(settings.getByText('1 PR ou issue aguarda a primeira leitura.')).toBeVisible()

    const recheck = settings.getByRole('button', { name: 'Verificar de novo' })
    await setGitHub(page, baseURL, 'missing')
    await recheck.click()
    await expect(status).toHaveText('Instale o GitHub CLI (gh) neste computador e entre pelo terminal.')
    await setGitHub(page, baseURL, 'unread')
    await recheck.click()
    await expect(status).toHaveText('Não foi possível ler o estado do GitHub CLI. Confira o login no terminal com gh auth status.')
    await setGitHub(page, baseURL, 'signed-out')
    await recheck.click()
    await expect(status).toHaveText('Entre no GitHub pelo terminal deste computador.')

    await page.reload()
    await expect(drawer).toBeVisible()
    await expect(status).toHaveText('Entre no GitHub pelo terminal deste computador.')
    await expectCompactContent(page)
    await expectInViewport(drawer)
    await expectInViewport(recheck)
    const automationLink = settings.getByRole('link', { name: 'Ver automações' })
    await expectInViewport(automationLink)
    await automationLink.click()
    await expect(page).toHaveURL(new RegExp(`/automacoes\\?bot=${bot.id}$`))
    const filter = page.getByTestId('filter-bot')
    await expect(filter).toContainText(bot.name)
    await expectCompactContent(page)
    await expectInViewport(filter)
    const row = page.getByTestId('automation-list').getByRole('button', { name: new RegExp(automation.name) })
    await expectInViewport(row)
  } finally {
    await remove(page, baseURL, bot.id)
  }
})

test('uma automação do GitHub avisa da desconexão na lista, no detalhe e no painel do bot', async ({ page, baseURL }) => {
  await page.setViewportSize({ width: 1500, height: 900 })
  await setGitHub(page, baseURL, 'signed-in')
  const bot = await createBot(page, baseURL, 'Bot Aviso GitHub')
  try {
    const automation = await createGitHubAutomation(page, baseURL, bot)
    await setGitHub(page, baseURL, 'signed-out')
    await page.goto(`/automacoes?bot=${bot.id}`)
    const row = page.getByTestId('automation-list').getByTestId('automation-row').filter({ hasText: automation.name })
    await expect(row.getByTestId('github-wont-fire')).toHaveText(warning)
    await row.click()
    await expect(page.getByTestId('automation-detail').getByTestId('github-wont-fire')).toHaveText(warning)

    await page.goto(`/bots/${bot.id}`)
    const panelRow = page.getByTestId('bot-automations').getByTestId('automation-row').filter({ hasText: automation.name })
    await expect(panelRow.getByTestId('github-wont-fire')).toHaveText(warning)
  } finally {
    await remove(page, baseURL, bot.id)
  }
})

test('o cartão no chat preserva o link para o PR de um run de evento ao recarregar', async ({ page, baseURL }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await setGitHub(page, baseURL, 'signed-in')
  const bot = await createBot(page, baseURL, 'Bot Lugar GitHub')
  try {
    const automation = await createGitHubAutomation(page, baseURL, bot)
    const runId = randomUUID()
    const text = 'Veja o comentário no PR.'
    const url = 'https://github.com/exemplo/loja-demo/pull/42'
    // A fixture do gh só fornece autenticação. A rota de semeadura permite
    // usar um cartão de run que não começou, sem fabricar chamadas ao GitHub.
    await seedAutomationChat(page, baseURL, {
      sessionId: bot.chat_session_id,
      id: `not-started:${runId}`,
      text: 'Não começou',
      payload: {
        presentation: 'automation-run-not-started',
        run: {
          runId,
          trigger: 'event',
          instructionsLength: text.length,
          automation: { id: automation.id, name: automation.name, botId: bot.id, once: null },
          place: { kind: 'pr', repo: 'exemplo/loja-demo', number: 42, url },
        },
        error: 'O chat estava ocupado',
        text,
        at: Date.now(),
      },
    })

    await page.goto(`/bots/${bot.id}`)
    const run = page.getByTestId('automation-row').filter({ hasText: automation.name })
    const link = run.getByTestId('run-place').and(run.getByRole('link', { name: 'PR exemplo/loja-demo#42' }))
    await expect(link).toHaveAttribute('href', url)
    await expectCompactContent(page)
    await expectInViewport(link)
    await page.reload()
    await expect(link).toHaveAttribute('href', url)
    await expectCompactContent(page)
    await expectInViewport(link)
  } finally {
    await remove(page, baseURL, bot.id)
  }
})
