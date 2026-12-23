import { mkdir, mkdtemp, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { dirname, join, relative } from 'node:path'
import type { Page } from '@playwright/test'
import { expect, test } from './fixtures'

const HEADERS = { 'X-Maestro': '1' }
const NONE = 'Nenhum (bot geral)'

function headers(baseURL: string | undefined) {
  return { ...HEADERS, Origin: new URL(baseURL!).origin }
}

interface Project { id: number; name: string; path: string }

async function listProjects(page: Page): Promise<Project[]> {
  const response = await page.request.get('/api/projects', { headers: HEADERS })
  return (await response.json()) as Project[]
}

/** A project of the test's own, in a disposable folder next to the seeded ones. */
async function createProject(page: Page, baseURL: string | undefined, name: string, ...inside: string[]) {
  const seeded = (await listProjects(page)).find((entry) => entry.name === 'Loja Demo')!
  // Only write inside the server's disposable fake home, never the real user's home.
  expect(relative(tmpdir(), seeded.path)).toMatch(/^maestro-e2e-[^/]+\/home\/projetos\/loja-demo$/)
  const root = await mkdtemp(join(dirname(seeded.path), 'projeto-do-bot-'))
  const path = join(root, ...inside)
  await mkdir(path, { recursive: true })
  const response = await page.request.post('/api/projects', { headers: headers(baseURL), data: { name, path, color: '#2f81f7' } })
  expect(response.status()).toBe(201)
  return { ...((await response.json()) as Project), root }
}

async function linkedProjectOf(page: Page, botId: string) {
  const response = await page.request.get(`/api/bots/${botId}`, { headers: HEADERS })
  return ((await response.json()) as { linked_project_id: number | null }).linked_project_id
}

async function cleanup(page: Page, baseURL: string | undefined, botId: string | null, project?: { id: number; root: string }) {
  await page.goto('about:blank')
  if (botId) await page.request.delete(`/api/bots/${botId}`, { headers: headers(baseURL) })
  if (!project) return
  await page.request.delete(`/api/projects/${project.id}`, { headers: headers(baseURL) })
  await rm(project.root, { recursive: true, force: true })
}

async function openDialog(page: Page) {
  await page.goto('/inicio')
  await page.getByRole('button', { name: 'Novo bot' }).first().click()
  await page.getByRole('menuitem', { name: 'Novo bot' }).click()
  const dialog = page.getByRole('dialog')
  await expect(dialog.getByRole('textbox', { name: 'Nome' })).toBeFocused()
  return dialog
}

test('criar com projeto só pelo teclado, ver nas configurações, trocar e limpar', async ({ page, baseURL }) => {
  let botId: string | null = null
  try {
    const projects = await listProjects(page)
    const store = projects.find((entry) => entry.name === 'Loja Demo')!
    const panelProject = projects.find((entry) => entry.name === 'Painel Demo')!

    const dialog = await openDialog(page)
    await dialog.getByRole('textbox', { name: 'Nome' }).fill('Bot Projeto')
    const field = dialog.getByRole('button', { name: 'Projeto', exact: true })
    await page.keyboard.press('Tab')
    await expect(field).toBeFocused()
    await expect(field).toHaveText(NONE)

    // Esc fecha só o menu.
    await page.keyboard.press('Enter')
    const none = page.getByRole('menuitemradio', { name: NONE })
    await expect(none).toBeFocused()
    await expect(page.getByRole('menuitemradio', { name: /Sem projeto/ })).toHaveCount(0)
    await expect(page.getByRole('menuitemradio', { name: /^Loja Demo/ })).toContainText(store.path)
    await page.keyboard.press('Escape')
    await expect(page.getByRole('menu')).toHaveCount(0)
    await expect(dialog).toBeVisible()
    await expect(field).toBeFocused()

    await page.keyboard.press('Enter')
    await expect(none).toBeFocused()
    await page.keyboard.press('ArrowDown')
    await page.keyboard.press('Enter')
    await expect(field).toHaveText('Loja Demo')
    await expect(field).toBeFocused()
    await page.keyboard.press('Control+Enter')
    await expect(page).toHaveURL(/\/bots\/[^/?#]+$/)
    botId = new URL(page.url()).pathname.split('/').pop()!
    await expect.poll(() => linkedProjectOf(page, botId!)).toBe(store.id)

    await page.goto(`/bots/${botId}?panel=settings`)
    const setting = page.getByTestId('bot-settings').getByRole('button', { name: 'Projeto', exact: true })
    await expect(setting).toHaveText('Loja Demo')

    await setting.click()
    await page.getByRole('menuitemradio', { name: /^Painel Demo/ }).click()
    await expect.poll(() => linkedProjectOf(page, botId!)).toBe(panelProject.id)
    await page.reload()
    await expect(setting).toHaveText('Painel Demo')

    await setting.click()
    await page.getByRole('menuitemradio', { name: NONE }).click()
    await expect.poll(() => linkedProjectOf(page, botId!)).toBeNull()
    await page.reload()
    await expect(setting).toHaveText(NONE)
  } finally {
    await cleanup(page, baseURL, botId)
  }
})

for (const [where, url] of [
  ['painel da página do bot', (id: string) => `/bots/${id}?panel=settings`],
  ['Preferências → Bots', () => '/preferencias?aba=bots'],
] as const) {
  test(`projeto removido do Maestro: ${where} passa a mostrar bot genérico sem recarregar`, async ({ page, baseURL, consoleErrors }) => {
    let botId: string | null = null
    const project = await createProject(page, baseURL, 'Projeto Removível')
    try {
      const created = await page.request.post('/api/bots', {
        headers: headers(baseURL), data: { name: 'Bot Projeto Removido', linked_project_id: project.id },
      })
      expect(created.status()).toBe(201)
      botId = ((await created.json()) as { id: string }).id

      const failed: string[] = []
      page.on('response', (r) => { if (r.status() >= 400) failed.push(new URL(r.url()).pathname) })
      await page.goto(url(botId))
      if (where.startsWith('Preferências')) await page.getByTestId('bots-row').filter({ hasText: 'Bot Projeto Removido' }).click()
      const settings = page.getByTestId('bot-settings')
      const setting = settings.getByRole('button', { name: 'Projeto', exact: true })
      await expect(setting).toHaveText('Projeto Removível')

      const removed = await page.request.delete(`/api/projects/${project.id}`, { headers: headers(baseURL) })
      expect(removed.status()).toBe(204)
      await expect(setting).toHaveText(NONE)
      expect(await linkedProjectOf(page, botId)).toBeNull()
      // A remoção por outro cliente não avisa a lista de projetos desta aba (anterior a este campo): ela ainda lê o git
      // e as conversas do projeto removido e leva 404. Só esses são esperados.
      expect(failed.filter((path) => !path.startsWith(`/api/projects/${project.id}/`))).toEqual([])
      await page.goto('about:blank')
      consoleErrors.splice(0, consoleErrors.length, ...consoleErrors.filter((m) => !/status of 404/.test(m)))
    } finally {
      await cleanup(page, baseURL, botId, project)
    }
  })
}

test('projeto removido pela própria tela: o bot volta a genérico e o projeto sai do menu, sem recarregar', async ({ page, baseURL }) => {
  let botId: string | null = null
  const project = await createProject(page, baseURL, 'Projeto Removido Pela Tela')
  try {
    const created = await page.request.post('/api/bots', {
      headers: headers(baseURL), data: { name: 'Bot Projeto Tela', linked_project_id: project.id },
    })
    expect(created.status()).toBe(201)
    botId = ((await created.json()) as { id: string }).id

    await page.goto(`/bots/${botId}?panel=settings`)
    const setting = page.getByTestId('bot-settings').getByRole('button', { name: 'Projeto', exact: true })
    await expect(setting).toHaveText('Projeto Removido Pela Tela')
    await page.evaluate(() => { (window as unknown as { sameDocument: boolean }).sameDocument = true })

    await page.getByRole('link', { name: 'Projetos', exact: true }).click()
    await page.locator(`main a[href^="/projects/${project.id}"]`).first().click()
    await page.getByRole('button', { name: 'Mais ações do projeto' }).click()
    await page.getByRole('menuitem', { name: 'Remover' }).click()
    await page.getByTestId('confirm-remove-ok').click()
    await expect(page).toHaveURL(/\/inicio|\/inbox/)

    // Volta pelo histórico até as configurações do bot, ainda no mesmo documento.
    await page.goBack()
    await page.goBack()
    await page.goBack()
    await expect(page).toHaveURL(new RegExp(`/bots/${botId}\\?panel=settings`))
    await expect(setting).toHaveText(NONE)
    await setting.click()
    await expect(page.getByRole('menuitemradio', { name: /^Loja Demo/ })).toBeVisible()
    await expect(page.getByRole('menuitemradio', { name: /^Projeto Removido Pela Tela/ })).toHaveCount(0)
    expect(await page.evaluate(() => (window as unknown as { sameDocument?: boolean }).sameDocument)).toBe(true)
  } finally {
    await cleanup(page, baseURL, botId, project)
  }
})

test('caminho longo da pasta quebra linha no menu, sem esticá-lo nem rolar na horizontal', async ({ page, baseURL }) => {
  const project = await createProject(
    page, baseURL, 'Projeto Caminho Longo',
    'um_diretorio_com_um_nome_bem_longo_sem_nenhum_ponto_de_quebra_de_linha_para_o_navegador',
  )
  try {
    // Na tela estreita o menu lateral é uma gaveta; o diálogo abre numa tela larga e depois a janela encolhe.
    const dialog = await openDialog(page)
    await page.setViewportSize({ width: 400, height: 600 })
    await dialog.getByRole('button', { name: 'Projeto', exact: true }).click()
    const menu = page.getByRole('menu', { name: 'Projeto' })
    await expect(menu).toBeInViewport({ ratio: 1 })
    expect(await menu.evaluate((element) => element.scrollWidth - element.clientWidth)).toBe(0)

    // Em tela larga o menu não acompanha o tamanho do caminho.
    await page.keyboard.press('Escape')
    await page.setViewportSize({ width: 1920, height: 1080 })
    await dialog.getByRole('button', { name: 'Projeto', exact: true }).click()
    await expect(menu).toBeInViewport({ ratio: 1 })
    expect(await menu.evaluate((element) => element.getBoundingClientRect().width)).toBeLessThan(520)
  } finally {
    await cleanup(page, baseURL, null, project)
  }
})
