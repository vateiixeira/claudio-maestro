import { rm } from 'node:fs/promises'
import type { Page } from '@playwright/test'
import { createAutomation } from './automations-support'
import { createBot, headers, remove, seed, type Bot } from './bots-items-support'
import { expect, test } from './fixtures'
import { createProject, type Project } from './project-support'

// O que as execuções de um bot levam à Conversa principal. Os pedidos são reais: o agente falso do servidor de E2E pede
// permissão (ou termina em erro) quando o prompt da automação leva as marcas `[e2e:...]` (`scripts/e2e_server.py`).
// Cada teste cria o próprio bot e o apaga no `finally`.

const ONE = 'Limpe o build [e2e:permissao]'
const TWO = 'Rode os dois comandos [e2e:duas-permissoes]'
const FAIL = 'Falhe agora [e2e:falha]'

interface Run { id: string; title: string; status: string; sessionId: string | null }

async function runsOf(page: Page, baseURL: string | undefined, automationId: string): Promise<Run[]> {
  const response = await page.request.get(`/api/automations/${automationId}/runs`, { headers: headers(baseURL) })
  const body = await response.json() as { runs: Run[] } | Run[]
  return Array.isArray(body) ? body : body.runs
}

async function startRun(page: Page, baseURL: string | undefined, bot: Bot, name: string, prompt: string, letBotReact = true): Promise<Run & { sessionId: string; automationId: string }> {
  const automation = await createAutomation(page, baseURL, bot, name, { prompt, enabled: false, runsIn: 'new' })
  // Sem reagir, o resultado vira uma nota: não abre um pedido novo na principal.
  if (!letBotReact) {
    const changed = await page.request.patch(`/api/automations/${automation.id}`, { headers: headers(baseURL), data: { bot: { botId: bot.id, letBotReact: false } } })
    expect(changed.ok(), await changed.text()).toBeTruthy()
  }
  const started = await page.request.post(`/api/automations/${automation.id}/run`, { headers: headers(baseURL) })
  expect(started.ok(), await started.text()).toBeTruthy()
  let found: Run | undefined
  await expect.poll(async () => {
    found = (await runsOf(page, baseURL, automation.id))[0]
    return Boolean(found?.sessionId)
  }).toBe(true)
  return { ...found!, sessionId: found!.sessionId!, automationId: automation.id }
}

async function pendingPrompts(page: Page, baseURL: string | undefined, bot: Bot) {
  const response = await page.request.get(`/api/bots/${bot.id}/round-prompts`, { headers: headers(baseURL) })
  return await response.json() as { sessionId: string; prompts: { prompt_id: string }[] }[]
}

const rounds = (page: Page) => page.getByTestId('round-prompt')
const roundCards = (page: Page) => page.getByTestId('round-prompts').getByTestId('permission-card')
const column = (page: Page) => page.getByTestId('chat-composer-column')

test.describe('execuções do bot na Conversa principal', () => {
  test.use({ viewport: { width: 1280, height: 800 } })

  test('dois pedidos da mesma execução: responder o primeiro deixa o segundo, nos dois lugares', async ({ page, context, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Dois Pedidos')
    try {
      await page.goto(`/bots/${bot.id}`)
      await expect(column(page)).toBeVisible()
      // Com a tela aberta: o cartão chega sem recarregar.
      const run = await startRun(page, baseURL, bot, 'Dois comandos', TWO)
      await expect(rounds(page)).toHaveCount(1)
      await expect(rounds(page)).toHaveAccessibleName(`Da execução: ${run.title}`)
      await expect(rounds(page).getByTestId('round-title')).toHaveText(run.title)
      await expect(roundCards(page)).toHaveCount(2)

      const own = await context.newPage()
      await own.goto(`/sessions/${run.sessionId}`)
      await expect(own.getByTestId('permission-card')).toHaveCount(2)
      // Na conversa da própria execução não há o bloco da principal.
      await expect(own.getByTestId('round-prompts')).toHaveCount(0)

      await roundCards(page).filter({ hasText: 'echo primeiro' }).getByTestId('allow-once').click()
      await expect(roundCards(page)).toHaveCount(1)
      await expect(roundCards(page)).toContainText('echo segundo')
      await expect(own.getByTestId('permission-card')).toHaveCount(1)
      await expect(own.getByTestId('permission-card')).toContainText('echo segundo')

      await roundCards(page).getByTestId('allow-once').click()
      await expect(page.getByTestId('round-prompts')).toHaveCount(0)
      await expect(own.getByTestId('permission-card')).toHaveCount(0)
      await own.close()
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })

  test('pedido respondido em outro lugar some da principal sem recarregar', async ({ page, context, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Outro Lugar')
    try {
      const run = await startRun(page, baseURL, bot, 'Limpar o build', ONE)
      await page.goto(`/bots/${bot.id}`)
      await expect(roundCards(page)).toHaveCount(1)
      await expect(roundCards(page)).toContainText('rm -rf build')

      const other = await context.newPage()
      await other.goto(`/sessions/${run.sessionId}`)
      await other.getByTestId('permission-card').getByTestId('allow-once').click()
      await expect(other.getByTestId('permission-card')).toHaveCount(0)
      await expect(page.getByTestId('round-prompts')).toHaveCount(0)
      await other.close()
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })

  test('o segundo a responder lê "Já respondido" e o cartão some', async ({ page, baseURL, consoleErrors }) => {
    const bot = await createBot(page, baseURL, 'Bot Já Respondido')
    try {
      // A principal deixa de ouvir o servidor, como uma tela que ainda não soube da resposta.
      let deaf = false
      await page.routeWebSocket(/\/ws$/, (ws) => {
        const server = ws.connectToServer()
        server.onMessage((message) => { if (!deaf) ws.send(message) })
      })
      await startRun(page, baseURL, bot, 'Limpar o build', ONE)
      await page.goto(`/bots/${bot.id}`)
      await expect(roundCards(page)).toHaveCount(1)
      deaf = true
      const [round] = await pendingPrompts(page, baseURL, bot)
      const answered = await page.request.post(`/api/sessions/${round!.sessionId}/prompts/${round!.prompts[0]!.prompt_id}`, {
        headers: headers(baseURL), data: { decision: 'deny' },
      })
      expect(answered.ok(), await answered.text()).toBeTruthy()

      await roundCards(page).getByTestId('allow-once').click()
      await expect(page.getByTestId('round-prompts-notice')).toHaveText('Já respondido')
      await expect(page.getByTestId('round-prompts')).toHaveCount(0)
      // O navegador registra o 409 sozinho; é a única mensagem tolerada.
      expect(consoleErrors.filter((m) => !/Failed to load resource.*409/.test(m))).toEqual([])
      consoleErrors.length = 0
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })

  test('a pergunta de um item criado pela execução aparece na principal, e responder a tira de lá', async ({ page, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Item da Execução')
    try {
      const run = await startRun(page, baseURL, bot, 'Olhar o servidor', 'Olhe o servidor')
      await page.goto(`/bots/${bot.id}`)
      const card = page.getByTestId('chat-question')
      await expect(column(page)).toBeVisible()
      await expect(card).toHaveCount(0)

      const made = await page.request.post('/api/e2e/bot-items', {
        headers: headers(baseURL),
        data: {
          bot_id: bot.id, session_id: run.sessionId, title: 'Servidor lento', status: 'needs_you',
          question: { text: 'A busca demorou.', ask: { prompt: 'Posso investigar?', options: [{ label: 'Pode, só leitura' }, { label: 'Não, eu cuido' }] } },
        },
      })
      expect(made.status(), await made.text()).toBe(201)
      await expect(card).toHaveCount(1)
      await expect(card).toContainText('Posso investigar?')
      await expect(card.getByTestId('ask-option')).toHaveCount(2)

      await card.getByTestId('ask-option').first().click()
      await expect(card).toHaveCount(0)
      await page.reload()
      await expect(column(page)).toBeVisible()
      await expect(page.getByTestId('chat-question')).toHaveCount(0)
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })

  test('a execução em erro não conta em "espera você"; com permissão pendente, conta', async ({ page, baseURL }, info) => {
    const bot = await createBot(page, baseURL, 'Bot Contagem')
    try {
      const failed = await startRun(page, baseURL, bot, 'Vai falhar', FAIL)
      await expect.poll(async () => (await runsOf(page, baseURL, failed.automationId))[0]!.status).toBe('dispatch_failed')

      // Na barra lateral os bots têm a própria contagem (o filtro das conversas abertas é o dos projetos).
      const sidebarBots = page.getByTestId('bots-toggle')
      await page.goto(`/bots/${bot.id}`)
      await expect(column(page)).toBeVisible()
      await expect(page).toHaveTitle('Cláudio Maestro')
      await expect(page.getByTestId('inbox-count')).toHaveCount(0)
      await expect(sidebarBots).toHaveAccessibleName(/0 esperam você/)
      await expect(page.getByTestId('needs-row')).toHaveCount(0)
      await info.attach('erro-principal', { body: await page.screenshot(), contentType: 'image/png' })

      await page.goto('/inbox')
      await expect(page.locator('[data-test="inbox-tab"][data-tab="pede-voce"]')).toBeVisible()
      await expect(page.getByRole('listbox').getByRole('option')).toHaveCount(0)
      await expect(page).toHaveTitle('Cláudio Maestro')

      await page.goto(`/bots/${bot.id}`)
      await page.getByRole('tab', { name: 'Conversas' }).click()
      const row = page.getByTestId('chat-row').filter({ hasText: failed.title })
      await expect(row).toHaveCount(1)
      await expect(row.locator('[data-shape="error"]')).toBeVisible()

      // Em Conversas ela fica entre as que já responderam, com o motivo escrito.
      await page.goto('/sessions?estado=ja-responderam')
      const listed = page.getByTestId('conversation-row').filter({ hasText: failed.title })
      await expect(listed).toHaveCount(1)
      await expect(listed).toContainText('Parou com erro')
      await page.goto('/sessions?estado=espera-voce')
      await expect(page.locator('[data-test="conversations-chip"][data-state="espera-voce"]')).toBeVisible()
      await expect(page.getByTestId('conversation-row')).toHaveCount(0)

      // Com um pedido de permissão pendente, outra execução conta.
      const asking = await startRun(page, baseURL, bot, 'Vai pedir', ONE)
      await expect.poll(async () => (await pendingPrompts(page, baseURL, bot)).length).toBe(1)
      // Na tela do próprio bot.
      await page.goto(`/bots/${bot.id}`)
      await expect(page).toHaveTitle('(1) Cláudio Maestro')
      await expect(page.getByTestId('inbox-count').first()).toHaveText('1')
      await expect(sidebarBots).toHaveAccessibleName(/1 espera você/)
      await page.goto('/inbox')
      await expect(page.getByRole('listbox').getByRole('option')).toHaveCount(1)
      await expect(page.getByRole('listbox').getByRole('option')).toContainText(asking.title)
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })

  test('o resultado é uma linha recolhida, sem o cabeçalho repetido e nunca um balão da pessoa', async ({ page, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Resultado')
    try {
      await page.goto(`/bots/${bot.id}`)
      await expect(column(page)).toBeVisible()
      await startRun(page, baseURL, bot, 'Resumo diário', 'Faça o resumo do dia')

      const row = page.locator('[data-test="automation-row"]').filter({ hasText: 'Resultado de "Resumo diário"' })
      const check = async () => {
        await expect(row).toHaveCount(1)
        await expect(row.getByTestId('report-body')).toHaveCount(0)
        await expect(page.getByTestId('user-message').filter({ hasText: 'Resumo diário' })).toHaveCount(0)
        await row.getByTestId('automation-row-toggle').click()
        await expect(row.getByTestId('report-body')).toContainText('Resposta de teste:')
        await expect(row.getByTestId('report-body')).toContainText('Faça o resumo do dia')
        await expect(row.getByTestId('report-body')).not.toContainText('Resultado de "Resumo diário"')
      }
      await check()
      await page.reload()
      await check()
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })

  test('com a principal ocupada, o resultado na fila não vira balão da pessoa', async ({ page, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Fila')
    try {
      // A principal fica parada num pedido dela mesma.
      await page.goto(`/bots/${bot.id}`)
      const sent = await page.request.post(`/api/sessions/${bot.chat_session_id}/messages`, { headers: headers(baseURL), data: { text: ONE } })
      expect(sent.ok(), await sent.text()).toBeTruthy()
      await expect(page.getByTestId('permission-card')).toHaveCount(1)
      await startRun(page, baseURL, bot, 'Resumo na fila', 'Faça o resumo do dia')

      const row = page.locator('[data-test="automation-row"]').filter({ hasText: 'Resultado de "Resumo na fila"' })
      for (const reload of [false, true]) {
        if (reload) await page.reload()
        await expect(row).toHaveCount(1)
        await expect(row).toContainText('Na fila')
        await expect(page.getByTestId('user-message').filter({ hasText: 'Resumo na fila' })).toHaveCount(0)
      }
      await page.getByTestId('permission-card').getByTestId('allow-once').click()
      await expect(row).not.toContainText('Na fila')
      await expect(row).toHaveCount(1)
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })

  test('a aprovação de um ajudante de uma execução aparece na principal que não coordena nada', async ({ page, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Ajudante')
    // O ajudante trabalha num projeto só deste teste: apagá-lo leva a conversa junto, e os outros specs não a encontram nas listas.
    let project: (Project & { root: string }) | null = null
    try {
      const run = await startRun(page, baseURL, bot, 'Delegar limpeza', 'Delegue a limpeza')
      await page.goto(`/bots/${bot.id}`)
      await expect(column(page)).toBeVisible()
      await expect(page.getByTestId('worker-approval-card')).toHaveCount(0)

      project = await createProject(page, baseURL, 'Projeto do ajudante')
      const helper = await page.request.post('/api/e2e/bot-helper', {
        headers: headers(baseURL), data: { sessionId: run.sessionId, folder: project.path, title: 'Limpar a pasta', spec: ONE },
      })
      expect(helper.status(), await helper.text()).toBe(201)

      const card = page.getByTestId('worker-approval-card')
      await expect(card).toHaveCount(1)
      await expect(card).toContainText('Limpar a pasta')
      await expect(card).toContainText('rm -rf build')
      // A principal não coordena: sem o painel dos ajudantes.
      await expect(page.getByTestId('worker-dock')).toHaveCount(0)
      await card.getByTestId('worker-approval-allow').click()
      await expect(card).toHaveCount(0)
    } finally {
      await remove(page, baseURL, bot.id)
      if (project) {
        const removed = await page.request.delete(`/api/projects/${project.id}`, { headers: headers(baseURL) })
        await rm(project.root, { recursive: true, force: true })
        expect(removed.status()).toBe(204)
      }
    }
  })

  for (const width of [1280, 390]) {
    test(`em ${width} px o cartão cabe inteiro, com título longo, nos temas Maestro e Dracula`, async ({ page, baseURL }) => {
      await page.setViewportSize({ width, height: 844 })
      const bot = await createBot(page, baseURL, `Bot Largura ${width}`)
      const shots = process.env.E2E_SHOTS
      try {
        await startRun(page, baseURL, bot, 'Uma automação com um nome bem comprido para forçar o corte do rótulo no cartão', ONE)
        await startRun(page, baseURL, bot, 'Resumo de um nome também bem comprido para a linha do resultado não estourar', 'Faça o resumo do dia')
        await page.goto(`/bots/${bot.id}`)
        await expect(roundCards(page)).toHaveCount(1)
        const row = page.locator('[data-test="automation-row"]').filter({ hasText: 'Resultado de' })
        await expect(row).toHaveCount(1)
        for (const theme of ['maestro', 'dracula']) {
          await page.evaluate((t) => document.documentElement.setAttribute('data-theme', t), theme)
          for (const open of [false, true]) {
            if (open) await row.getByTestId('automation-row-toggle').click()
            expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
            expect(await page.getByTestId('conversation-scroller').evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true)
            await roundCards(page).scrollIntoViewIfNeeded()
            for (const element of [rounds(page), roundCards(page), row]) {
              const box = (await element.boundingBox())!
              expect(box.x).toBeGreaterThanOrEqual(0)
              expect(box.x + box.width).toBeLessThanOrEqual(width)
            }
            await expect(roundCards(page).getByTestId('allow-once')).toBeInViewport({ ratio: 1 })
            await expect(roundCards(page).getByTestId('deny')).toBeInViewport({ ratio: 1 })
            if (shots) await page.screenshot({ path: `${shots}/cartao-${width}-${theme}-${open ? 'aberto' : 'recolhido'}.png` })
            if (open) await row.getByTestId('automation-row-toggle').click()
          }
        }
      } finally {
        await remove(page, baseURL, bot.id)
      }
    })

    test(`em ${width} px a rolagem não pula quando chega um resultado com a pessoa lendo uma resposta longa`, async ({ page, baseURL }) => {
      await page.setViewportSize({ width, height: 844 })
      const bot = await createBot(page, baseURL, `Bot Leitura ${width}`)
      try {
        const long = Array.from({ length: 80 }, (_, i) => `linha ${i + 1}`).join('\n\n')
        const sent = await page.request.post(`/api/sessions/${bot.chat_session_id}/messages`, { headers: headers(baseURL), data: { text: long } })
        expect(sent.ok(), await sent.text()).toBeTruthy()
        await page.goto(`/bots/${bot.id}`)
        const scroller = page.getByTestId('conversation-scroller')
        await expect(page.getByText('linha 80').last()).toBeVisible()
        await expect(page.getByTestId('turn-end').last()).toBeVisible()
        await scroller.hover()
        await page.mouse.wheel(0, -700)
        const top = () => scroller.evaluate((el) => el.scrollTop)
        await expect.poll(() => scroller.evaluate((el) => el.scrollHeight - el.scrollTop - el.clientHeight)).toBeGreaterThan(300)
        let before = -1
        await expect.poll(async () => { const now = await top(); const still = now === before; before = now; return still }, { intervals: [200] }).toBe(true)

        const ends = await page.getByTestId('turn-end').count()
        await startRun(page, baseURL, bot, 'Resumo longo', 'Faça o resumo do dia')
        await expect(page.locator('[data-test="automation-row"]').filter({ hasText: 'Resultado de "Resumo longo"' })).toHaveCount(1)
        await expect(page.getByTestId('turn-end')).toHaveCount(ends + 1)
        expect(Math.abs(await top() - before)).toBeLessThanOrEqual(2)
        // De volta ao fim, o resultado está lá.
        await page.getByTestId('jump-to-end').click()
        await expect(page.getByTestId('turn-end').last()).toBeInViewport()
      } finally {
        await remove(page, baseURL, bot.id)
      }
    })

    test(`em ${width} px a rolagem não pula quando um cartão entra ou some com a pessoa lendo acima`, async ({ page, context, baseURL }) => {
      test.setTimeout(60_000)
      await page.setViewportSize({ width, height: 844 })
      const bot = await createBot(page, baseURL, `Bot Rolagem ${width}`)
      try {
        const long = Array.from({ length: 80 }, (_, i) => `linha ${i + 1}`).join('\n\n')
        const sent = await page.request.post(`/api/sessions/${bot.chat_session_id}/messages`, { headers: headers(baseURL), data: { text: long } })
        expect(sent.ok(), await sent.text()).toBeTruthy()
        await page.goto(`/bots/${bot.id}`)
        const scroller = page.getByTestId('conversation-scroller')
        await expect(page.getByText('linha 80').last()).toBeVisible()
        await expect(page.getByTestId('turn-end').last()).toBeVisible()
        await expect.poll(() => scroller.evaluate((el) => el.scrollHeight > el.clientHeight * 2)).toBe(true)
        await scroller.hover()
        await page.mouse.wheel(0, -700)
        await expect.poll(() => scroller.evaluate((el) => el.scrollHeight - el.scrollTop - el.clientHeight)).toBeGreaterThan(300)
        const top = () => scroller.evaluate((el) => el.scrollTop)
        // A roda rola com animação: espera parar.
        let before = -1
        await expect.poll(async () => { const now = await top(); const still = now === before; before = now; return still }, { intervals: [200] }).toBe(true)

        const run = await startRun(page, baseURL, bot, 'Limpar o build', ONE, false)
        await expect(roundCards(page)).toHaveCount(1)
        expect(Math.abs(await top() - before), 'quando o cartão entra').toBeLessThanOrEqual(2)
        await expect(page.getByTestId('jump-to-end')).toBeVisible()

        const other = await context.newPage()
        await other.goto(`/sessions/${run.sessionId}`)
        await other.getByTestId('permission-card').getByTestId('allow-once').click()
        await expect(page.getByTestId('round-prompts')).toHaveCount(0)
        expect(Math.abs(await top() - before), 'quando o cartão some').toBeLessThanOrEqual(2)
        await other.close()
      } finally {
        await remove(page, baseURL, bot.id)
      }
    })
  }
})
