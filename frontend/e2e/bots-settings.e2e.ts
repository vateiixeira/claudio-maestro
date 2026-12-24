import { writeFileSync } from 'node:fs'
import { join } from 'node:path'
import type { Locator, Page } from '@playwright/test'
import { expect, test } from './fixtures'

const HEADERS = { 'X-Maestro': '1' }

interface Bot { id: string; name: string; home: string; [key: string]: unknown }

function headers(baseURL: string | undefined) {
  return { ...HEADERS, Origin: new URL(baseURL!).origin }
}

async function createBot(page: Page, baseURL: string | undefined, name: string): Promise<Bot> {
  const created = await page.request.post('/api/bots', { headers: headers(baseURL), data: { name } })
  expect(created.status()).toBe(201)
  return (await created.json()) as Bot
}

async function getBot(page: Page, baseURL: string | undefined, id: string): Promise<Bot> {
  const response = await page.request.get(`/api/bots/${id}`, { headers: headers(baseURL) })
  return (await response.json()) as Bot
}

// O banco vale para a execução toda: todo bot criado aqui sai no `finally`.
async function remove(page: Page, baseURL: string | undefined, ...ids: Array<string | undefined>) {
  // Sai da tela antes: com a página aberta, o bot apagado faria a tela reler memória e skills e levar 404.
  await page.goto('about:blank')
  for (const id of ids) if (id) await page.request.delete(`/api/bots/${id}`, { headers: headers(baseURL) })
}

function settings(page: Page): Locator {
  return page.getByTestId('bot-settings')
}

test('cada campo das configurações grava sozinho', async ({ page, baseURL }) => {
  const bot = await createBot(page, baseURL, 'Bot Config Um')
  try {
    await page.goto(`/bots/${bot.id}?panel=settings`)
    const panel = settings(page)
    await expect(panel).toBeVisible()

    // Nome: grava ao sair do campo ou no Enter.
    const name = panel.getByRole('textbox', { name: 'Nome do bot' })
    await name.fill('Bot Config Novo')
    await name.press('Enter')
    await expect.poll(async () => (await getBot(page, baseURL, bot.id)).name).toBe('Bot Config Novo')

    // Modelo.
    await panel.getByRole('button', { name: 'Modelo' }).click()
    await page.getByRole('menuitemradio', { name: /^Haiku/ }).click()
    await expect.poll(async () => (await getBot(page, baseURL, bot.id)).model).not.toBeNull()
    // Raciocínio: as opções ficam à vista; a primeira é o padrão dos chats.
    const efforts = panel.getByRole('radiogroup', { name: 'Raciocínio' }).getByRole('radio')
    await efforts.nth(1).click()
    await expect(efforts.nth(1)).toBeChecked()
    await expect.poll(async () => (await getBot(page, baseURL, bot.id)).effort).not.toBeNull()

    // Permissões: sem "plan"; "Sem perguntas" passa pela confirmação.
    const permissions = panel.getByRole('radiogroup', { name: 'Permissões' })
    await expect(permissions.getByRole('radio', { name: /plan/i })).toHaveCount(0)
    await permissions.getByRole('radio', { name: 'Aceita edições' }).click()
    await expect.poll(async () => (await getBot(page, baseURL, bot.id)).permission_mode).toBe('acceptEdits')
    await permissions.getByRole('radio', { name: 'Sem perguntas' }).click()
    const confirm = page.getByRole('alertdialog', { name: /Sem perguntas/ })
    await expect(confirm).toBeVisible()
    await expect(confirm.getByRole('button', { name: 'Cancelar' })).toBeFocused()
    await page.keyboard.press('Escape')
    await expect(confirm).toHaveCount(0)
    expect((await getBot(page, baseURL, bot.id)).permission_mode).toBe('acceptEdits')
    await permissions.getByRole('radio', { name: 'Sem perguntas' }).click()
    await page.getByRole('button', { name: 'Ativar sem perguntas' }).click()
    await expect.poll(async () => (await getBot(page, baseURL, bot.id)).permission_mode).toBe('bypassPermissions')

    // Itens parados.
    await panel.getByRole('radio', { name: '7 dias' }).click()
    await expect(panel.getByRole('radio', { name: '7 dias' })).toBeChecked()
    await expect.poll(async () => String((await getBot(page, baseURL, bot.id)).items_stale)).toBe('7')

    // Pausar.
    await panel.getByRole('switch', { name: 'Ativo' }).click()
    await expect.poll(async () => (await getBot(page, baseURL, bot.id)).paused).toBe(true)
    await expect(page.getByText('Pausado. Nada roda por você até você retomar.')).toBeVisible()
    await panel.getByRole('switch', { name: 'Ativo' }).click()
    await expect.poll(async () => (await getBot(page, baseURL, bot.id)).paused).toBe(false)

    // Notificações: "Silenciar" desliga e trava os três interruptores.
    const three = ['Precisa de permissão', 'Tarefa concluída', 'Não conseguiu terminar']
    await panel.getByRole('switch', { name: 'Tarefa concluída' }).click()
    await expect.poll(async () => ((await getBot(page, baseURL, bot.id)).notifications as Record<string, boolean>).taskComplete).toBe(false)
    await panel.getByRole('switch', { name: 'Silenciar notificações' }).click()
    await expect.poll(async () => ((await getBot(page, baseURL, bot.id)).notifications as Record<string, boolean>).muted).toBe(true)
    for (const label of three) {
      await expect(panel.getByRole('switch', { name: label })).toBeDisabled()
      await expect(panel.getByRole('switch', { name: label })).not.toBeChecked()
    }
    await panel.getByRole('switch', { name: 'Silenciar notificações' }).click()
    await expect(panel.getByRole('switch', { name: 'Precisa de permissão' })).toBeEnabled()
    await expect(panel.getByRole('switch', { name: 'Precisa de permissão' })).toBeChecked()
    // O valor guardado de "Tarefa concluída" volta como estava (desligado).
    await expect(panel.getByRole('switch', { name: 'Tarefa concluída' })).not.toBeChecked()

    // Recarregar mantém tudo.
    await page.reload()
    await expect(settings(page).getByRole('textbox', { name: 'Nome do bot' })).toHaveValue('Bot Config Novo')
    await expect(settings(page).getByRole('radio', { name: '7 dias' })).toBeChecked()
  } finally {
    await remove(page, baseURL, bot.id)
  }
})

test('nome repetido mostra a recusa do backend e volta ao nome anterior', async ({ page, baseURL, consoleErrors }) => {
  const a = await createBot(page, baseURL, 'Bot Config Dupla A')
  const b = await createBot(page, baseURL, 'Bot Config Dupla B')
  try {
    await page.goto(`/bots/${b.id}?panel=settings`)
    const name = settings(page).getByRole('textbox', { name: 'Nome do bot' })
    await name.fill('Bot Config Dupla A')
    await name.press('Enter')
    await expect(settings(page).getByTestId('settings-error')).toContainText('Já existe outro bot com esse nome.')
    await expect(name).toHaveValue('Bot Config Dupla B')
    expect((await getBot(page, baseURL, b.id)).name).toBe('Bot Config Dupla B')
    // O navegador registra o erro HTTP esperado da recusa.
    consoleErrors.splice(0, consoleErrors.length, ...consoleErrors.filter((m) => !/status of 4\d\d/.test(m)))
  } finally {
    await remove(page, baseURL, a.id, b.id)
  }
})

test('o item Configurações do menu do bot abre o painel de configurações', async ({ page, baseURL }) => {
  const bot = await createBot(page, baseURL, 'Bot Config Menu')
  try {
    await page.goto('/inicio')
    await page.getByRole('button', { name: 'Ações de Bot Config Menu' }).click()
    await page.getByRole('menuitem', { name: /^Configurações do bot/ }).click()
    await expect(page).toHaveURL(new RegExp(`/bots/${bot.id}\\?panel=settings`))
    await expect(settings(page)).toBeVisible()
  } finally {
    await remove(page, baseURL, bot.id)
  }
})

test('alma: edita e grava ao sair do campo; conflito oferece as duas saídas', async ({ page, baseURL, consoleErrors }) => {
  const bot = await createBot(page, baseURL, 'Bot Config Alma')
  const soulFile = join(bot.home, 'SOUL.md')
  try {
    await page.goto(`/bots/${bot.id}?panel=settings`)
    const panel = settings(page)
    await expect(panel.getByTestId('soul-status')).toHaveText('Salvo')

    // "Editar tudo" abre o texto inteiro; sair do campo grava.
    await panel.getByRole('button', { name: 'Editar tudo' }).click()
    const area = panel.getByTestId('soul-textarea')
    await expect(area).toBeFocused()
    await area.fill('# Alma\n\nPrimeira versão.\n')
    await expect(panel.getByTestId('soul-status')).toHaveText('Não salvo')
    await panel.getByRole('heading', { name: 'Alma e memória' }).click()
    await expect(panel.getByTestId('soul-status')).toHaveText('Salvo')
    const saved = await page.request.get(`/api/bots/${bot.id}/soul`, { headers: headers(baseURL) })
    expect((await saved.json()).text).toContain('Primeira versão.')

    // Conflito: o arquivo muda no disco enquanto há edição pendente.
    await area.fill('# Alma\n\nMinha edição.\n')
    writeFileSync(soulFile, '# Alma\n\nTexto do disco.\n')
    await panel.getByRole('heading', { name: 'Alma e memória' }).click()
    await expect(panel.getByTestId('soul-conflict')).toBeVisible()
    await expect(panel.getByTestId('soul-conflict')).toContainText('SOUL.md mudou no disco.')
    await panel.getByRole('button', { name: 'Usar a do disco' }).click()
    await expect(panel.getByTestId('soul-conflict')).toHaveCount(0)
    await expect(area).toHaveValue(/Texto do disco\./)

    // De novo, agora mantendo a minha.
    await area.fill('# Alma\n\nMinha segunda edição.\n')
    writeFileSync(soulFile, '# Alma\n\nOutro texto do disco.\n')
    await panel.getByRole('heading', { name: 'Alma e memória' }).click()
    await expect(panel.getByTestId('soul-conflict')).toBeVisible()
    await panel.getByRole('button', { name: 'Manter a minha' }).click()
    await expect(panel.getByTestId('soul-conflict')).toHaveCount(0)
    await expect(panel.getByTestId('soul-status')).toHaveText('Salvo')
    const final = await page.request.get(`/api/bots/${bot.id}/soul`, { headers: headers(baseURL) })
    expect((await final.json()).text).toContain('Minha segunda edição.')
    // O navegador registra os 409 esperados do conflito; qualquer outro erro continua valendo.
    expect(consoleErrors.filter((m) => m.includes('409')).length).toBeGreaterThan(0)
    consoleErrors.splice(0, consoleErrors.length, ...consoleErrors.filter((m) => !m.includes('409')))
  } finally {
    await remove(page, baseURL, bot.id)
  }
})

test('alma: abre por trechos, e editar um trecho não mexe nos outros', async ({ page, baseURL }) => {
  const bot = await createBot(page, baseURL, 'Bot Config Trechos')
  try {
    writeFileSync(join(bot.home, 'SOUL.md'), '# Quem é\n\nCuida da loja.\n\n# Como fala\n\nFrases curtas.\n')
    await page.goto(`/bots/${bot.id}?panel=settings`)
    const read = settings(page).getByTestId('soul-read')
    await expect(read.getByTestId('text-part')).toHaveCount(2)
    await read.getByRole('button', { name: 'Editar Como fala' }).click()
    await read.getByRole('textbox', { name: 'Editar Como fala' }).fill('# Como fala\n\nFrases curtas e diretas.')

    // Sair com o trecho mudado pergunta antes; cancelar mantém o que foi escrito.
    await page.getByRole('tab', { name: 'Conversas' }).click()
    const leave = page.getByRole('dialog', { name: 'Sair sem salvar o trecho?' })
    await expect(leave).toBeVisible()
    await leave.getByRole('button', { name: 'Cancelar' }).click()

    await read.getByRole('button', { name: 'Salvar trecho' }).click()
    await expect(read.getByRole('button', { name: 'Salvar trecho' })).toHaveCount(0)
    const saved = await page.request.get(`/api/bots/${bot.id}/soul`, { headers: headers(baseURL) })
    expect((await saved.json()).text).toBe('# Quem é\n\nCuida da loja.\n\n# Como fala\n\nFrases curtas e diretas.\n')
  } finally {
    await remove(page, baseURL, bot.id)
  }
})

test('sair com um conflito da alma aberto pergunta antes', async ({ page, baseURL, consoleErrors }) => {
  const bot = await createBot(page, baseURL, 'Bot Config Saida')
  try {
    await page.goto(`/bots/${bot.id}?panel=settings`)
    const panel = settings(page)
    await panel.getByRole('button', { name: 'Editar tudo' }).click()
    const area = panel.getByTestId('soul-textarea')
    await area.fill('# Alma\n\nRascunho.\n')
    writeFileSync(join(bot.home, 'SOUL.md'), '# Alma\n\nMudou no disco.\n')
    await panel.getByRole('heading', { name: 'Alma e memória' }).click()
    await expect(panel.getByTestId('soul-conflict')).toBeVisible()

    // Fechar o painel pergunta; Esc mantém tudo como estava.
    await page.getByRole('button', { name: 'Esconder painel' }).click()
    const leave = page.getByTestId('soul-leave-dialog')
    await expect(leave).toBeVisible()
    await expect(leave.getByRole('button', { name: 'Usar a do disco' })).toBeFocused()
    await page.keyboard.press('Escape')
    await expect(leave).toHaveCount(0)
    await expect(panel.getByTestId('soul-conflict')).toBeVisible()

    // Trocar de aba do painel também pergunta.
    await page.getByRole('tab', { name: 'Conversas' }).click()
    await expect(page.getByTestId('soul-leave-dialog')).toBeVisible()
    await page.keyboard.press('Escape')

    // Mudar de rota pergunta; "Usar a do disco" deixa sair.
    await page.getByRole('link', { name: 'Início', exact: true }).first().click()
    await expect(page.getByTestId('soul-leave-dialog')).toBeVisible()
    await page.getByTestId('soul-leave-theirs').click()
    await expect(page).toHaveURL(/\/inicio$/)
    // O navegador registra o 409 esperado do conflito.
    consoleErrors.splice(0, consoleErrors.length, ...consoleErrors.filter((m) => !m.includes('409')))
  } finally {
    await remove(page, baseURL, bot.id)
  }
})

test('memória: lembrar, editar, esquecer, histórico com autor e desfazer', async ({ page, baseURL }) => {
  const bot = await createBot(page, baseURL, 'Bot Config Memoria')
  try {
    await page.goto(`/bots/${bot.id}?panel=settings`)
    const panel = settings(page)
    const add = panel.getByRole('textbox', { name: 'Adicionar à memória' })

    // Vazio não grava.
    await add.press('Enter')
    await expect(panel.getByText('Escreva algumas palavras antes.')).toBeVisible()

    await add.fill('Gosta de café sem açúcar')
    await add.press('Enter')
    const fact = panel.getByTestId('memory-fact').filter({ hasText: 'Gosta de café sem açúcar' })
    await expect(fact).toBeVisible()
    await expect(add).toHaveValue('')

    // Salvar pelo botão.
    await add.fill('Mora em Curitiba')
    await panel.getByTestId('memory-add-save').click()
    await expect(panel.getByTestId('memory-fact').filter({ hasText: 'Mora em Curitiba' })).toBeVisible()

    // Editar.
    await fact.getByTestId('memory-fact-edit').click()
    const input = panel.getByTestId('memory-fact-input')
    await input.fill('Gosta de café com leite')
    await input.press('Enter')
    await expect(panel.getByTestId('memory-fact').filter({ hasText: 'Gosta de café com leite' })).toBeVisible()
    await expect(panel.getByText('Gosta de café sem açúcar')).toHaveCount(0)

    // Esquecer.
    await panel.getByTestId('memory-fact').filter({ hasText: 'Mora em Curitiba' }).getByTestId('memory-fact-forget').click()
    await expect(panel.getByText('Mora em Curitiba')).toHaveCount(0)

    // Histórico: o autor e o desfazer.
    await panel.getByRole('tab', { name: 'Histórico' }).click()
    const entries = panel.getByTestId('history-entry')
    await expect(entries.first()).toBeVisible()
    await expect(panel.getByTestId('history-author').first()).toContainText('Você, nas configurações')
    await expect(entries.first()).toContainText('Esqueceu')
    await entries.first().getByTestId('history-undo').click()
    await panel.getByRole('tab', { name: 'O que sabe' }).click()
    await expect(panel.getByTestId('memory-fact').filter({ hasText: 'Mora em Curitiba' })).toBeVisible()
  } finally {
    await remove(page, baseURL, bot.id)
  }
})

test('memória: "Desfazer" no aviso traz de volta o fato esquecido', async ({ page, baseURL }) => {
  const bot = await createBot(page, baseURL, 'Bot Config Esquecer')
  try {
    await page.goto(`/bots/${bot.id}?panel=settings`)
    const add = settings(page).getByRole('textbox', { name: 'Adicionar à memória' })
    await add.fill('Prefere reuniões de manhã')
    await add.press('Enter')
    const fact = settings(page).getByTestId('memory-fact').filter({ hasText: 'Prefere reuniões de manhã' })
    await fact.getByTestId('memory-fact-forget').click()
    await expect(fact).toHaveCount(0)
    await page.getByRole('button', { name: 'Desfazer', exact: true }).click()
    await expect(fact).toHaveCount(1)
  } finally {
    await remove(page, baseURL, bot.id)
  }
})

test('skills: lista só de leitura', async ({ page, baseURL }) => {
  const bot = await createBot(page, baseURL, 'Bot Config Skills')
  try {
    await page.goto(`/bots/${bot.id}?panel=settings`)
    const panel = settings(page)
    await expect(panel.getByRole('heading', { name: 'Skills', exact: true })).toBeVisible()
    await expect(panel.getByText('Só leitura. Para mudar, edite os arquivos na pasta do bot.')).toBeVisible()
  } finally {
    await remove(page, baseURL, bot.id)
  }
})

test('trocar de bot com as configurações abertas não mostra nem grava a alma do outro', async ({ page, baseURL }) => {
  const a = await createBot(page, baseURL, 'Bot Config Ana')
  const b = await createBot(page, baseURL, 'Bot Config Beto')
  const puts: string[] = []
  page.on('request', (request) => {
    if (request.method() === 'PUT' && request.url().includes('/soul')) puts.push(`${request.url()}::${request.postData() ?? ''}`)
  })
  try {
    await page.goto(`/bots/${a.id}?panel=settings`)
    const panel = settings(page)
    await panel.getByRole('button', { name: 'Editar tudo' }).click()
    await panel.getByTestId('soul-textarea').fill('# Ana\n\nSó da Ana.\n')
    await page.goto(`/bots/${b.id}?panel=settings`)
    await expect(settings(page).getByRole('textbox', { name: 'Nome do bot' })).toHaveValue('Bot Config Beto')
    await expect(settings(page).getByTestId('soul-status')).toHaveText('Salvo')
    await expect(settings(page).getByText('Só da Ana.')).toHaveCount(0)
    const soulB = await page.request.get(`/api/bots/${b.id}/soul`, { headers: headers(baseURL) })
    expect((await soulB.json()).text).not.toContain('Só da Ana.')
    expect(puts.filter((p) => p.includes(`/bots/${b.id}/`) && p.includes('Só da Ana.'))).toEqual([])
  } finally {
    await remove(page, baseURL, a.id, b.id)
  }
})

test('apagar pelas configurações pede confirmação e leva ao Início', async ({ page, baseURL }) => {
  const bot = await createBot(page, baseURL, 'Bot Config Apagar')
  let id: string | undefined = bot.id
  try {
    await page.goto(`/bots/${bot.id}?panel=settings`)
    await settings(page).getByRole('button', { name: /^Apagar bot/ }).click()
    const dialog = page.getByRole('dialog', { name: 'Apagar Bot Config Apagar?' })
    await expect(dialog).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(dialog).toHaveCount(0)
    expect((await page.request.get(`/api/bots/${bot.id}`, { headers: headers(baseURL) })).status()).toBe(200)

    await settings(page).getByRole('button', { name: /^Apagar bot/ }).click()
    await dialog.getByRole('button', { name: 'Apagar bot' }).click()
    await expect(page).toHaveURL(/\/inicio$/)
    await expect(page.locator(`a[href^="/bots/${bot.id}"]`)).toHaveCount(0)
    id = undefined
  } finally {
    await remove(page, baseURL, id)
  }
})

test('na tela estreita as configurações abrem na gaveta e o foco volta ao fechar', async ({ page, baseURL }) => {
  const bot = await createBot(page, baseURL, 'Bot Config Estreito')
  try {
    await page.setViewportSize({ width: 1000, height: 800 })
    await page.goto(`/bots/${bot.id}?panel=settings`)
    const drawer = page.getByRole('dialog', { name: 'Bot Config Estreito' })
    await expect(drawer).toBeVisible()
    await expect(drawer.getByTestId('bot-settings')).toBeVisible()
    // Abrindo direto na rota, o foco já está dentro da gaveta (primeiro controle das configurações).
    await expect(drawer.getByTestId('settings-picture')).toBeFocused()
    await page.keyboard.press('Escape')
    await expect(drawer).toHaveCount(0)
    await expect(page.getByRole('button', { name: /Mostrar painel/ })).toBeFocused()
  } finally {
    await remove(page, baseURL, bot.id)
  }
})

test('Preferências: aba Bots entre Orquestração e Execução, com a lista e as configurações do bot', async ({ page, baseURL }) => {
  const bot = await createBot(page, baseURL, 'Bot Config Prefs')
  try {
    await page.goto('/preferencias')
    const tabs = page.getByRole('tab')
    const names = (await tabs.allInnerTexts()).map((t) => t.trim())
    const bots = names.findIndex((t) => t.startsWith('Bots'))
    expect(bots).toBeGreaterThan(-1)
    expect(names[bots - 1]).toMatch(/Orquestra/)
    expect(names[bots + 1]).toMatch(/Execu/)

    await page.getByTestId('tab-bots').click()
    await expect(page).toHaveURL(/aba=bots/)
    await page.getByTestId('bots-row').filter({ hasText: 'Bot Config Prefs' }).click()
    await expect(page).toHaveURL(new RegExp(`aba=bots&bot=${bot.id}|bot=${bot.id}`))
    await expect(settings(page)).toBeVisible()
    await expect(settings(page).getByRole('textbox', { name: 'Nome do bot' })).toHaveValue('Bot Config Prefs')
    await page.getByRole('button', { name: 'Voltar para Bots' }).click()
    await expect(page).not.toHaveURL(/bot=/)
  } finally {
    await remove(page, baseURL, bot.id)
  }
})
