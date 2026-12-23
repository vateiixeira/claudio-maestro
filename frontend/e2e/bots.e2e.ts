import type { Page } from '@playwright/test'
import { expect, test } from './fixtures'

const HEADERS = { 'X-Maestro': '1' }

// Percurso de ponta a ponta das telas dos bots (marco 48). Os detalhes de cada tela ficam em
// bots-base, bots-screens e bots-settings; aqui a ordem é a de quem usa.
test('percurso: criar, conversar, renomear, pausar, configurar, mudar a preferência e apagar', async ({ page, baseURL }) => {
  const headers = { ...HEADERS, Origin: new URL(baseURL!).origin }
  let botId: string | null = null
  let preferenceChanged = false

  const botIdFromUrl = (): string => {
    const match = /\/bots\/([^/?#]+)/.exec(new URL(page.url()).pathname)
    if (!match) throw new Error(`URL sem bot: ${page.url()}`)
    return match[1]!
  }
  const openSection = (): ReturnType<Page['getByRole']> => page.getByRole('region', { name: 'Conversas abertas' })
  const settings = page.getByTestId('bot-settings')

  try {
    // 1. Criar pelo "+" da seção Bots.
    await page.goto('/inicio')
    await page.getByRole('button', { name: 'Novo bot' }).first().click()
    await page.getByRole('menuitem', { name: 'Novo bot' }).click()
    const dialog = page.getByRole('dialog')
    await dialog.getByRole('textbox', { name: 'Nome' }).fill('Bot Percurso')
    await dialog.getByRole('button', { name: 'Criar' }).click()
    await expect(page).toHaveURL(/\/bots\/[^/?#]+$/)
    botId = botIdFromUrl()

    // 2. A linha na barra lateral e a página do bot.
    await expect(page.locator(`a[href="/bots/${botId}"]:not([data-test="nav-bots"])`).first()).toContainText('Bot Percurso')
    await expect(page.getByRole('button', { name: 'Abrir a página de Bot Percurso' })).toBeVisible()
    await expect(page.getByRole('heading', { level: 1, name: 'Bot Percurso' })).toBeAttached()

    // O chat do bot: em "Conversas abertas", com o mascote e o nome do bot, abre a página do bot, e nunca sob um projeto.
    const group = openSection().locator(`[data-test="bot-session-group"][data-bot-id="${botId}"]`)
    await expect(group).toBeVisible()
    await expect(group.getByTestId('bot-session-head').getByTestId('bot-avatar')).toBeVisible()
    await expect(group.getByTestId('bot-session-name')).toHaveText('Bot Percurso')
    await expect(page.locator(`[data-test="project"] a[href*="/bots/${botId}"]`)).toHaveCount(0)
    await group.getByTestId('project-session').first().click()
    await expect(page).toHaveURL(new RegExp(`/bots/${botId}\\?chat=`))
    await expect(page.getByRole('button', { name: 'Abrir a página de Bot Percurso' })).toBeVisible()

    // 3. Mandar mensagem e ver a resposta do fake.
    const composer = page.getByRole('combobox', { name: 'Mensagem para a sessão' })
    await composer.fill('ola bot do percurso')
    await composer.press('Enter')
    await expect(page.getByRole('paragraph').filter({ hasText: /^ola bot do percurso$/ })).toBeVisible()
    await expect(page.getByText(/^Resposta de teste:/).first()).toBeVisible()

    // 4. Abrir um chat lateral.
    await page.getByRole('button', { name: 'Nova conversa com Bot Percurso' }).click()
    await page.getByRole('menuitem', { name: 'Nova conversa à parte' }).click()
    const tabs = page.getByRole('navigation', { name: 'Conversas' })
    await expect(tabs.getByRole('link')).toHaveCount(2)
    await tabs.getByRole('link', { name: 'Conversa principal' }).click()
    await expect(page.getByRole('paragraph').filter({ hasText: /^ola bot do percurso$/ })).toBeVisible()

    // 5. Renomear pelo menu de contexto.
    await page.getByRole('button', { name: 'Ações de Bot Percurso' }).click()
    await page.getByRole('menuitem', { name: 'Renomear' }).click()
    const rename = page.getByRole('textbox', { name: 'Novo nome de Bot Percurso' })
    await rename.fill('Bot Percurso Novo')
    await rename.press('Enter')
    await expect(page.getByRole('button', { name: 'Abrir a página de Bot Percurso Novo' })).toBeVisible()
    await expect(group.getByTestId('bot-session-name')).toHaveText('Bot Percurso Novo')

    // 6. Pausar (faixa e compositor desligado) e retomar.
    await page.getByRole('button', { name: 'Ações de Bot Percurso Novo' }).click()
    await page.getByRole('menuitem', { name: 'Pausar bot' }).click()
    await expect(page.getByText('Pausado. Nada roda por você até você retomar.')).toBeVisible()
    await expect(page.getByTestId('composer-paused')).toContainText('Retome o bot para escrever.')
    await expect(page.getByRole('combobox', { name: 'Mensagem para a sessão' })).toHaveCount(0)
    await page.getByRole('button', { name: 'Retomar', exact: true }).click()
    await expect(page.getByText('Pausado. Nada roda por você até você retomar.')).toHaveCount(0)
    await expect(page.getByRole('combobox', { name: 'Mensagem para a sessão' })).toBeVisible()

    // 7. Editar a alma e salvar (pelas configurações do menu).
    await page.getByRole('button', { name: 'Ações de Bot Percurso Novo' }).click()
    await page.getByRole('menuitem', { name: /^Configurações do bot/ }).click()
    await expect(settings).toBeVisible()
    await settings.getByRole('button', { name: 'Editar tudo' }).click()
    const area = settings.getByTestId('soul-textarea')
    await area.fill('# Alma\n\nAlma do percurso.\n')
    await expect(settings.getByTestId('soul-status')).toHaveText('Não salvo')
    await settings.getByRole('heading', { name: 'Alma e memória' }).click()
    await expect(settings.getByTestId('soul-status')).toHaveText('Salvo')
    const soul = await page.request.get(`/api/bots/${botId}/soul`, { headers })
    expect((await soul.json()).text).toContain('Alma do percurso.')

    // 8. Lembrar um fato e esquecê-lo.
    const add = settings.getByRole('textbox', { name: 'Adicionar à memória' })
    await add.fill('Prefere respostas curtas')
    await add.press('Enter')
    const fact = settings.getByTestId('memory-fact').filter({ hasText: 'Prefere respostas curtas' })
    await expect(fact).toBeVisible()
    await fact.getByTestId('memory-fact-forget').click()
    await expect(settings.getByText('Prefere respostas curtas')).toHaveCount(0)

    // 9. Mudar uma notificação.
    const taskComplete = settings.getByRole('switch', { name: 'Tarefa concluída' })
    await expect(taskComplete).toBeChecked()
    await taskComplete.click()
    await expect(taskComplete).not.toBeChecked()
    await expect.poll(async () => {
      const bot = (await (await page.request.get(`/api/bots/${botId}`, { headers })).json()) as { notifications: Record<string, boolean> }
      return bot.notifications.taskComplete
    }).toBe(false)

    // 10. Preferências → Bots: sem perguntar, a nova conversa principal não abre diálogo.
    await page.getByRole('link', { name: 'Preferências' }).click()
    await page.getByTestId('tab-bots').click()
    const ask = page.getByRole('switch', { name: 'Perguntar antes de uma nova conversa principal' })
    await expect(ask).toBeChecked()
    await ask.click()
    preferenceChanged = true
    await expect(ask).not.toBeChecked()
    await page.getByRole('link', { name: 'Início', exact: true }).first().click()
    await page.locator(`a[href="/bots/${botId}"]:not([data-test="nav-bots"])`).first().click()
    await expect(page).toHaveURL(new RegExp(`/bots/${botId}`))
    await page.getByRole('button', { name: 'Nova conversa com Bot Percurso Novo' }).click()
    await page.getByRole('menuitem', { name: /Nova conversa principal/ }).click()
    await expect(page).toHaveURL(new RegExp(`/bots/${botId}\\?chat=`))
    await expect(page.getByRole('dialog', { name: 'Começar uma nova conversa principal?' })).toHaveCount(0)

    // O chat do bot continua fora de qualquer projeto.
    await expect(page.locator(`[data-test="project"] a[href*="/bots/${botId}"]`)).toHaveCount(0)

    // 11. Apagar.
    await page.getByRole('button', { name: 'Ações de Bot Percurso Novo' }).click()
    await page.getByRole('menuitem', { name: 'Apagar bot' }).click()
    const confirm = page.getByRole('dialog', { name: 'Apagar Bot Percurso Novo?' })
    await confirm.getByRole('button', { name: 'Apagar bot' }).click()
    await expect(page).toHaveURL(/\/inicio$/)
    await expect(page.locator(`a[href^="/bots/${botId}"]`)).toHaveCount(0)
    await expect(page.getByText('Bot Percurso Novo')).toHaveCount(0)
    botId = null
  } finally {
    // O banco vale para a execução toda: devolve a preferência e tira o bot, saindo da tela antes.
    if (preferenceChanged) {
      await page.goto('/preferencias?aba=bots')
      const ask = page.getByRole('switch', { name: 'Perguntar antes de uma nova conversa principal' })
      if (!(await ask.isChecked())) await ask.click()
      await expect(ask).toBeChecked()
    }
    await page.goto('about:blank')
    if (botId) await page.request.delete(`/api/bots/${botId}`, { headers })
  }
})
