import type { Page } from '@playwright/test'
import { expect, test } from './fixtures'

const HEADERS = { 'X-Maestro': '1' }

// O banco vale para a execução toda: todo bot criado aqui sai no `finally`, para não aparecer
// nos specs que listam sessões.
async function deleteBot(page: Page, baseURL: string | undefined, id: string | null) {
  if (!id) return
  const headers = { ...HEADERS, Origin: new URL(baseURL!).origin }
  // The open page may be marking the chat as seen right now: leaving first keeps that request from finding no session.
  await page.goto('about:blank')
  await page.request.delete(`/api/bots/${id}`, { headers })
}

function botIdFromUrl(page: Page): string {
  const match = /\/bots\/([^/?#]+)/.exec(new URL(page.url()).pathname)
  if (!match) throw new Error(`URL sem bot: ${page.url()}`)
  return match[1]!
}

async function createBotByDialog(page: Page, name: string): Promise<string> {
  await page.getByRole('button', { name: 'Novo bot' }).first().click()
  await page.getByRole('menuitem', { name: 'Novo bot' }).click()
  const dialog = page.getByRole('dialog')
  await expect(dialog.getByRole('heading', { name: 'Novo bot' })).toBeVisible()
  await expect(dialog.getByRole('textbox', { name: 'Nome' })).toBeFocused()
  await dialog.getByRole('textbox', { name: 'Nome' }).fill(name)
  await dialog.getByRole('button', { name: 'Criar' }).click()
  await expect(page).toHaveURL(/\/bots\/[^/?#]+$/)
  await expect(dialog).toHaveCount(0)
  return botIdFromUrl(page)
}

test('criar um bot pelo diálogo leva à página dele, com a linha na barra lateral e o chat agrupado', async ({ page, baseURL }) => {
  let botId: string | null = null
  try {
    await page.goto('/inicio')
    // Sem bots, a seção mostra o convite.
    await expect(page.getByText('Seu colega de IA')).toBeVisible()
    botId = await createBotByDialog(page, 'Bot Telas Um')

    await expect(page.getByRole('button', { name: 'Abrir a página de Bot Telas Um' })).toBeVisible()
    // A página tem um h1 com o nome do bot (para leitores de tela).
    await expect(page.getByRole('heading', { level: 1, name: 'Bot Telas Um' })).toBeAttached()
    // A linha da seção Bots.
    const row = page.locator(`a[href="/bots/${botId}"]:not([data-test="nav-bots"])`).first()
    await expect(row).toContainText('Bot Telas Um')
    // O chat em "Conversas abertas", sob uma linha com o nome do bot.
    const chatLink = page.locator(`a[href^="/bots/${botId}?chat="]`)
    await expect(chatLink).toHaveCount(1)
    // Esc fecha o diálogo e Cancelar também: abre de novo e cancela.
    await page.getByRole('button', { name: 'Novo bot' }).first().click()
    await page.getByRole('menuitem', { name: 'Novo bot' }).click()
    await expect(page.getByRole('dialog')).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(page.getByRole('dialog')).toHaveCount(0)
  } finally {
    await deleteBot(page, baseURL, botId)
  }
})

test('mandar mensagem ao bot mostra a resposta do fake; chat lateral ganha aba', async ({ page, baseURL }) => {
  let botId: string | null = null
  try {
    await page.goto('/inicio')
    botId = await createBotByDialog(page, 'Bot Telas Dois')

    const composer = page.getByRole('combobox', { name: 'Mensagem', exact: true })
    await composer.fill('ola bot de teste')
    await composer.press('Enter')
    await expect(page.getByRole('paragraph').filter({ hasText: /^ola bot de teste$/ })).toBeVisible()

    // À parte pelo "+".
    await page.getByRole('button', { name: 'Nova conversa com Bot Telas Dois' }).click()
    await page.getByRole('menuitem', { name: 'Nova conversa à parte' }).click()
    await expect(page).toHaveURL(/\/bots\/[^/?#]+\?chat=/)
    const tabs = page.getByRole('navigation', { name: 'Conversas' })
    await expect(tabs.getByRole('link')).toHaveCount(2)
    await expect(tabs.getByRole('link', { name: 'Conversa principal' })).toBeVisible()
    await expect(tabs.locator('[aria-current="page"]')).not.toHaveText('Conversa principal')

    // Voltar à conversa principal pela aba.
    await tabs.getByRole('link', { name: 'Conversa principal' }).click()
    await expect(page).toHaveURL(new RegExp(`/bots/${botId}$`))
    await expect(page.getByRole('paragraph').filter({ hasText: /^ola bot de teste$/ })).toBeVisible()
  } finally {
    await deleteBot(page, baseURL, botId)
  }
})

test('renomear pelo menu de contexto da barra lateral', async ({ page, baseURL }) => {
  let botId: string | null = null
  try {
    await page.goto('/inicio')
    botId = await createBotByDialog(page, 'Bot Telas Tres')

    await page.getByRole('button', { name: 'Ações de Bot Telas Tres' }).click()
    await page.getByRole('menuitem', { name: 'Renomear' }).click()
    const field = page.getByRole('textbox', { name: 'Novo nome de Bot Telas Tres' })
    await expect(field).toBeFocused()
    await field.fill('Bot Telas Tres Novo')
    await field.press('Enter')
    await expect(page.getByRole('button', { name: 'Abrir a página de Bot Telas Tres Novo' })).toBeVisible()
    await expect(page.locator(`a[href="/bots/${botId}"]:not([data-test="nav-bots"])`).first()).toContainText('Bot Telas Tres Novo')

    // Esc cancela a renomeação e não grava.
    await page.getByRole('button', { name: 'Ações de Bot Telas Tres Novo' }).click()
    await page.getByRole('menuitem', { name: 'Renomear' }).click()
    const again = page.getByRole('textbox', { name: 'Novo nome de Bot Telas Tres Novo' })
    await again.fill('Outro Nome')
    await again.press('Escape')
    await expect(page.getByRole('button', { name: 'Abrir a página de Bot Telas Tres Novo' })).toBeVisible()
    await expect(page.getByRole('textbox', { name: /Novo nome de/ })).toHaveCount(0)
  } finally {
    await deleteBot(page, baseURL, botId)
  }
})

test('pausar mostra a faixa e desliga o compositor; retomar volta ao normal', async ({ page, baseURL }) => {
  let botId: string | null = null
  try {
    await page.goto('/inicio')
    botId = await createBotByDialog(page, 'Bot Telas Quatro')
    const composer = page.getByRole('combobox', { name: 'Mensagem', exact: true })
    await expect(composer).toBeVisible()

    await page.getByRole('button', { name: 'Ações de Bot Telas Quatro' }).click()
    await page.getByRole('menuitem', { name: 'Pausar bot' }).click()
    await expect(page.getByText('Pausado. Nada roda por você até você retomar.')).toBeVisible()
    await expect(page.getByTestId('composer-paused')).toContainText('Retome o bot para escrever.')
    await expect(composer).toHaveCount(0)

    await page.getByRole('button', { name: 'Retomar', exact: true }).click()
    await expect(page.getByText('Pausado. Nada roda por você até você retomar.')).toHaveCount(0)
    await expect(page.getByRole('combobox', { name: 'Mensagem', exact: true })).toBeVisible()
  } finally {
    await deleteBot(page, baseURL, botId)
  }
})

test('Nova conversa principal pede confirmação e cancelar não cria nada', async ({ page, baseURL }) => {
  let botId: string | null = null
  try {
    await page.goto('/inicio')
    botId = await createBotByDialog(page, 'Bot Telas Cinco')
    const homeUrl = page.url()

    await page.getByRole('button', { name: 'Nova conversa com Bot Telas Cinco' }).click()
    await page.getByRole('menuitem', { name: /Nova conversa principal/ }).click()
    const confirm = page.getByRole('dialog', { name: 'Começar uma nova conversa principal?' })
    await expect(confirm).toBeVisible()
    await expect(confirm).toContainText('mantém a alma e a memória')
    await confirm.getByRole('button', { name: 'Cancelar' }).click()
    await expect(confirm).toHaveCount(0)
    await expect(page).toHaveURL(homeUrl)

    // Confirmar abre uma conversa nova (?chat=) como principal.
    await page.getByRole('button', { name: 'Nova conversa com Bot Telas Cinco' }).click()
    await page.getByRole('menuitem', { name: /Nova conversa principal/ }).click()
    await page.getByRole('dialog', { name: 'Começar uma nova conversa principal?' }).getByRole('button', { name: 'Começar do zero' }).click()
    await expect(page).toHaveURL(/\/bots\/[^/?#]+\?chat=/)
    await expect(page.getByRole('button', { name: 'Abrir a página de Bot Telas Cinco' })).toBeVisible()
  } finally {
    await deleteBot(page, baseURL, botId)
  }
})

test('apagar o bot pelo menu com a página aberta leva ao Início e some de toda a tela', async ({ page, baseURL }) => {
  let botId: string | null = null
  try {
    await page.goto('/inicio')
    botId = await createBotByDialog(page, 'Bot Telas Seis')

    await page.getByRole('button', { name: 'Ações de Bot Telas Seis' }).click()
    await page.getByRole('menuitem', { name: 'Apagar bot' }).click()
    const confirm = page.getByRole('dialog', { name: 'Apagar Bot Telas Seis?' })
    await expect(confirm).toBeVisible()
    await confirm.getByRole('button', { name: 'Apagar bot' }).click()

    await expect(page).toHaveURL(/\/inicio$/)
    await expect(page.locator(`a[href^="/bots/${botId}"]`)).toHaveCount(0)
    // A conversa do bot apagado também sai do Início e de "Conversas abertas".
    await expect(page.getByText('Bot Telas Seis')).toHaveCount(0)
    botId = null
  } finally {
    await deleteBot(page, baseURL, botId)
  }
})

test('bot apagado de fora com a página aberta leva ao Início com o aviso', async ({ page, baseURL, consoleErrors }) => {
  const headers = { ...HEADERS, Origin: new URL(baseURL!).origin }
  const created = await page.request.post('/api/bots', { headers, data: { name: 'Bot Telas Oito' } })
  expect(created.status()).toBe(201)
  const bot = (await created.json()) as { id: string }
  try {
    await page.goto(`/bots/${bot.id}`)
    await expect(page.getByRole('button', { name: 'Abrir a página de Bot Telas Oito' })).toBeVisible()
    expect((await page.request.delete(`/api/bots/${bot.id}`, { headers })).status()).toBe(204)
    // A tela reage na próxima leitura (evento do servidor ou nova leitura da lista).
    await page.reload()
    await expect(page).toHaveURL(/\/inicio$/)
    await expect(page.getByText('Este bot foi apagado.')).toBeVisible()
    // O navegador registra o 404 esperado da leitura do bot apagado; qualquer outro erro continua valendo.
    const expected = consoleErrors.filter((m) => m.includes('404'))
    expect(expected.length).toBeGreaterThan(0)
    consoleErrors.splice(0, consoleErrors.length, ...consoleErrors.filter((m) => !m.includes('404')))
  } finally {
    await page.request.delete(`/api/bots/${bot.id}`, { headers })
  }
})

test('o foco volta ao botão "+" da seção Bots quando o diálogo Novo bot fecha', async ({ page, baseURL }) => {
  let botId: string | null = null
  try {
    await page.goto('/inicio')
    botId = await createBotByDialog(page, 'Bot Telas Nove')
    const plus = page.getByRole('button', { name: 'Novo bot' }).first()
    await plus.click()
    await page.getByRole('menuitem', { name: 'Novo bot' }).click()
    await expect(page.getByRole('dialog')).toBeVisible()
    // O foco fica preso no diálogo: Shift+Tab a partir do nome vai ao último botão.
    await page.keyboard.press('Shift+Tab')
    await expect(page.getByRole('dialog').getByRole('button', { name: 'Criar' })).toBeFocused()
    await page.keyboard.press('Escape')
    await expect(page.getByRole('dialog')).toHaveCount(0)
    await expect(plus).toBeFocused()
  } finally {
    await deleteBot(page, baseURL, botId)
  }
})

test('abaixo de 1200 px o painel vira gaveta e o foco volta ao fechar', async ({ page, baseURL }) => {
  const headers = { ...HEADERS, Origin: new URL(baseURL!).origin }
  const created = await page.request.post('/api/bots', { headers, data: { name: 'Bot Telas Sete' } })
  expect(created.status()).toBe(201)
  const bot = (await created.json()) as { id: string }
  try {
    await page.setViewportSize({ width: 1000, height: 800 })
    await page.goto(`/bots/${bot.id}`)
    await expect(page.getByRole('dialog', { name: 'Bot Telas Sete' })).toHaveCount(0)
    const open = page.getByRole('button', { name: /Mostrar painel/ })
    await open.click()
    const drawer = page.getByRole('dialog', { name: 'Bot Telas Sete' })
    await expect(drawer).toBeVisible()
    // O foco inicial vai à aba em vista, não ao separador de largura.
    await expect(drawer.getByRole('tab', { name: 'Início' })).toBeFocused()
    await page.keyboard.press('Escape')
    await expect(drawer).toHaveCount(0)
    await expect(open).toBeFocused()
  } finally {
    await page.request.delete(`/api/bots/${bot.id}`, { headers })
  }
})

test('no celular o painel ocupa a tela inteira e "Ver a conversa" volta a ela', async ({ page, baseURL }) => {
  const headers = { ...HEADERS, Origin: new URL(baseURL!).origin }
  const created = await page.request.post('/api/bots', { headers, data: { name: 'Bot Telas Celular' } })
  expect(created.status()).toBe(201)
  const bot = (await created.json()) as { id: string }
  try {
    await page.setViewportSize({ width: 390, height: 844 })
    await page.goto(`/bots/${bot.id}`)
    await page.getByRole('button', { name: /Mostrar painel/ }).click()
    const drawer = page.getByRole('dialog', { name: 'Bot Telas Celular' })
    await expect(drawer).toBeVisible()
    const box = (await drawer.boundingBox())!
    expect(box.x).toBe(0)
    expect(box.width).toBe(390)
    for (const name of ['Início', 'Conversas', 'Configurações']) await expect(drawer.getByRole('tab', { name })).toBeInViewport({ ratio: 1 })
    await drawer.getByRole('button', { name: 'Ver a conversa' }).click()
    await expect(drawer).toHaveCount(0)
    await expect(page.getByRole('combobox', { name: 'Mensagem', exact: true })).toBeVisible()
  } finally {
    await page.request.delete(`/api/bots/${bot.id}`, { headers })
  }
})
