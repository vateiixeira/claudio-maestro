import { mkdirSync, rmSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import type { BrowserContext, Page } from '@playwright/test'
import { expect, openSeededSession, test } from './fixtures'

// Chat link -> reader -> real backend (locate and file routes). The files live in a folder of
// their own inside "Loja Demo", written and removed here; only the chat reply is injected.
const FOLDER = 'leitor-e2e'
const LONG = `relatorio-${'muito-comprido-sem-espacos-'.repeat(5)}final.txt`
const FILES: Record<string, string> = {
  'web/servico/rotas_e2e.py': 'import os\nprint(os)\nfim = 1\n',
  'web/Dockerfile': 'FROM python:3.13\n',
  'a/modelos_e2e.py': 'modelo a\n',
  'b/modelos_e2e.py': 'modelo b\n',
  'web/manuais/manual_e2e.md': '# Manual\n\n[código](../servico/rotas_e2e.py:2)\n',
  'x/notas_e2e.md': '# Notas X\n',
  'y/notas_e2e.md': '# Notas Y\n',
  'guia/leia.txt': 'leia o guia\n',
  'guia/sub/fundo.txt': 'no fundo\n',
  [`guia/${LONG}`]: 'longo\n',
}
let project = ''

test.beforeAll(async ({ request }) => {
  const response = await request.get('/api/projects', { headers: { 'X-Maestro': '1' } })
  const projects = (await response.json()) as { name: string; path: string }[]
  project = projects.find((item) => item.name === 'Loja Demo')!.path
  for (const [name, content] of Object.entries(FILES)) {
    const path = join(project, FOLDER, name)
    mkdirSync(dirname(path), { recursive: true })
    writeFileSync(path, content)
  }
})

test.afterAll(() => {
  if (project) rmSync(join(project, FOLDER), { recursive: true, force: true })
})

async function openChat(page: Page, text: string): Promise<string> {
  await page.route(/\/api\/sessions\/[0-9a-f-]+$/, async (route) => {
    const response = await route.fetch()
    const snapshot = await response.json()
    snapshot.items.push({ type: 'text', id: 'links-reply', parent_tool_use_id: null, text, streaming: false })
    await route.fulfill({ response, json: snapshot })
  })
  return openSeededSession(page)
}

/** Links of the chat open in a new tab. Its failed requests are expected, thrown errors are not. */
async function follow(page: Page, name: string, errors: string[]): Promise<Page> {
  const opened = page.waitForEvent('popup')
  await page.getByRole('link', { name, exact: true }).click()
  const reader = await opened
  reader.on('pageerror', (error) => errors.push(error.message))
  return reader
}

async function openReader(context: BrowserContext, url: string): Promise<Page> {
  const reader = await context.newPage()
  await reader.goto(url)
  return reader
}

test('um caminho incompleto do chat abre o arquivo certo na linha, e voltar retorna à conversa', async ({ page, context }) => {
  const errors: string[] = []
  const session = await openChat(page, 'Veja `servico/rotas_e2e.py:2–3` e o [Dockerfile](Dockerfile), mas não 127.0.0.1:5173 nem okhttp/4.12.0.')
  await expect(page.getByRole('link', { name: /127\.0\.0\.1|okhttp/ })).toHaveCount(0)

  const reader = await follow(page, 'servico/rotas_e2e.py:2–3', errors)
  await expect(reader.locator('mark')).toHaveText('print(os)')
  await expect(reader.getByTestId('file-path')).toHaveText(join(project, FOLDER, 'web/servico/rotas_e2e.py'))
  await expect(reader).toHaveURL(/caminho=.*web(%2F|\/)servico(%2F|\/)rotas_e2e\.py&linha=2$/)

  // In the same tab: the redirect replaces the incomplete address, so one "back" reaches the chat.
  const same = await openReader(context, `/sessions/${session}`)
  await same.goto(`/sessions/${session}/arquivo?caminho=${encodeURIComponent('servico/rotas_e2e.py')}`)
  await expect(same.locator('pre')).toContainText('import os')
  await same.goBack()
  await expect(same).toHaveURL(new RegExp(`/sessions/${session}$`))
  expect(errors).toEqual([])
})

test('um nome repetido vira uma lista navegável pelo teclado, e voltar retorna a ela', async ({ page }) => {
  const errors: string[] = []
  await openChat(page, 'Ver [os modelos](modelos_e2e.py).')
  const reader = await follow(page, 'os modelos', errors)
  await expect(reader.getByRole('heading', { name: 'Há 2 arquivos' })).toBeVisible()

  await reader.getByRole('link', { name: `${FOLDER}/b/modelos_e2e.py` }).focus()
  await reader.keyboard.press('Enter')
  await expect(reader.locator('pre')).toHaveText('modelo b\n')
  await reader.goBack()
  await expect(reader.getByRole('link', { name: `${FOLDER}/a/modelos_e2e.py` })).toBeVisible()
  expect(errors).toEqual([])
})

test('um link de pasta lista o conteúdo, desce nas subpastas e volta', async ({ page }) => {
  const errors: string[] = []
  await openChat(page, `Ver [a pasta do guia](${FOLDER}/guia/).`)
  const reader = await follow(page, 'a pasta do guia', errors)
  await expect(reader.getByRole('heading', { name: 'Conteúdo da pasta' })).toBeVisible()

  await reader.getByRole('link', { name: 'sub/', exact: true }).click()
  await reader.getByRole('link', { name: 'fundo.txt' }).click()
  await expect(reader.locator('pre')).toHaveText('no fundo\n')
  await reader.goBack()
  await expect(reader.getByRole('link', { name: 'fundo.txt' })).toBeVisible()
  await reader.goBack()
  await expect(reader.getByRole('link', { name: 'leia.txt' })).toBeVisible()

  // A long name breaks instead of scrolling the page on a narrow screen.
  await reader.setViewportSize({ width: 390, height: 800 })
  await reader.getByRole('link', { name: LONG }).click()
  await expect(reader.locator('pre')).toHaveText('longo\n')
  expect(await reader.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
  await expect(reader.getByRole('button', { name: 'Copiar caminho' })).toBeInViewport()
  await expect(reader.getByRole('link', { name: 'Baixar arquivo' })).toBeInViewport()
  expect(errors).toEqual([])
})

test('um Markdown com caminho incompleto abre no leitor de Markdown, ou vira lista', async ({ page }) => {
  const errors: string[] = []
  await openChat(page, 'Ver [o manual](manuais/manual_e2e.md) e [as notas](notas_e2e.md).')

  const manual = await follow(page, 'o manual', errors)
  await expect(manual.getByRole('heading', { name: 'Manual' })).toBeVisible()
  await expect(manual).toHaveURL(/\/ver\?caminho=.*web(%2F|\/)manuais(%2F|\/)manual_e2e\.md/)
  const code = await follow(manual, 'código', errors)
  await expect(code.locator('mark')).toHaveText('print(os)')

  const notes = await follow(page, 'as notas', errors)
  await notes.getByRole('link', { name: `${FOLDER}/y/notas_e2e.md` }).click()
  await expect(notes.getByRole('heading', { name: 'Notas Y' })).toBeVisible()
  await notes.goBack()
  await expect(notes.getByRole('heading', { name: 'Há 2 arquivos' })).toBeVisible()
  expect(errors).toEqual([])
})

test('file:// abre o arquivo, e o que não abre é explicado', async ({ page, context }) => {
  const errors: string[] = []
  const session = await openChat(page, `Ver [pelo endereço](file://${join(project, FOLDER, 'guia/leia.txt')}).`)
  const reader = await follow(page, 'pelo endereço', errors)
  await expect(reader.locator('pre')).toHaveText('leia o guia\n')

  const open = (path: string) => openReader(context, `/sessions/${session}/arquivo?caminho=${encodeURIComponent(path)}`)
  await expect((await open('/etc/hosts')).getByRole('alert')).toContainText('fora dos projetos')
  await expect((await open('nao_existe_e2e.py')).getByRole('alert')).toContainText('Não há nenhum arquivo')
  const scratch = await openReader(context, `/sessions/${session}/arquivo?rascunho=${encodeURIComponent(`/tmp/claude-1000/x/${session}/scratchpad/sumiu.txt`)}`)
  await expect(scratch.getByRole('alert')).toContainText('temporário e já foi apagado')
  expect(errors).toEqual([])
})
