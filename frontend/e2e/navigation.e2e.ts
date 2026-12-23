import { expect, openMoreSheet, test } from './fixtures'

test('a raiz leva ao Início e o cabeçalho abre cada tela', async ({ page }) => {
  await page.goto('/')
  await expect(page).toHaveURL(/\/inicio$/)
  await expect(page.getByRole('heading', { name: 'Início', level: 1 })).toBeVisible()

  const nav = page.getByRole('navigation', { name: 'Telas' })
  await expect(nav.getByTestId('nav-start')).toHaveAttribute('aria-current', 'page')

  await nav.getByTestId('nav-dashboard').click()
  await expect(page).toHaveURL(/\/dashboard$/)
  await expect(page.getByRole('heading', { name: 'Painel', level: 1 })).toBeVisible()

  await nav.getByTestId('nav-conversations').click()
  await expect(page).toHaveURL(/\/sessions$/)
  await expect(page.getByRole('heading', { name: 'Conversas', level: 1 })).toBeVisible()

  await nav.getByTestId('nav-deliveries').click()
  await expect(page).toHaveURL(/\/entregas$/)
  await expect(page.getByLabel('Dia anterior')).toBeVisible()

  await page.getByTestId('app-header').getByTestId('preferences').click()
  await expect(page).toHaveURL(/\/preferencias$/)
  await expect(page.getByRole('heading', { name: 'Preferências', level: 1 })).toBeVisible()
})

test('rotas da antiga organização de agentes redirecionam ao Início e não geram chamadas ao backend removido', async ({ page }) => {
  const orgCalls: string[] = []
  page.on('response', (response) => {
    const url = new URL(response.url())
    if (/^\/api\/(agents|tasks|decisions|agent-notices|org)/.test(url.pathname)) orgCalls.push(`${response.status()} ${url.pathname}`)
  })

  for (const path of ['/agentes/1', '/tarefas/3', '/tarefas', '/agentes']) {
    await page.goto(path)
    await expect(page).toHaveURL(/\/inicio$/)
    await expect(page.getByRole('heading', { name: 'Início', level: 1 })).toBeVisible()
  }

  const nav = page.getByRole('navigation', { name: 'Telas' })
  await expect(nav.getByRole('link', { name: 'Agentes' })).toHaveCount(0)
  await expect(nav.getByRole('link', { name: 'Tarefas' })).toHaveCount(0)

  await page.goto('/inbox')
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible()
  await page.waitForLoadState('networkidle')
  expect(orgCalls, 'chamadas a endpoints do org').toEqual([])
})

test('no celular a barra de baixo leva às telas principais e "Mais" sobe com o resto', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/inicio')
  const bar = page.getByTestId('bottom-bar')
  await expect(bar.getByRole('link')).toHaveText(['Início', /^\s*(\d+ aguardando você\s*)?Caixa\s*$/, 'Conversas', 'Projetos'])
  // Every target of the bar has the height of a thumb.
  for (const item of await bar.locator('a, button').all()) expect((await item.boundingBox())!.height).toBeGreaterThanOrEqual(44)
  await bar.getByRole('link', { name: 'Projetos', exact: true }).click()
  await expect(page).toHaveURL(/\/projects$/)
  await expect(page.getByRole('heading', { name: 'Projetos', level: 1 })).toBeVisible()

  let sheet = await openMoreSheet(page)
  await expect(sheet.getByRole('link', { name: 'Agentes' })).toHaveCount(0)
  // The column of the desktop is in the sheet too.
  await expect(sheet.getByRole('heading', { name: 'Conversas abertas' })).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(sheet).toHaveCount(0)
  await expect(bar.getByTestId('nav-more')).toBeFocused()

  sheet = await openMoreSheet(page)
  await sheet.getByRole('link', { name: 'Entregas', exact: true }).click()
  await expect(page).toHaveURL(/\/entregas$/)
  await expect(sheet).toHaveCount(0)
})

test('"Criar" oferece o que dá para começar e devolve o foco ao fechar', async ({ page }) => {
  await page.goto('/inicio')
  const create = page.getByRole('button', { name: 'Criar', exact: true })
  await create.click()
  await expect(page.getByRole('menuitem')).toHaveCount(4)
  await page.keyboard.press('Escape')
  await expect(page.getByRole('menuitem')).toHaveCount(0)
  await expect(create).toBeFocused()

  await create.click()
  await page.getByTestId('create-project').click()
  await expect(page).toHaveURL(/\/projects\/new$/)
})

test('a busca abre com Ctrl K em qualquer tela, leva a uma tela pelo teclado e Esc devolve o foco', async ({ page }) => {
  await page.goto('/preferencias')
  const toggle = page.getByTestId('search-toggle')
  await toggle.focus()
  await page.keyboard.press('Control+k')
  const input = page.getByRole('combobox', { name: 'Buscar' })
  await expect(input).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(input).toHaveCount(0)
  await expect(toggle).toBeFocused()

  await page.keyboard.press('Control+k')
  await input.fill('entregas')
  await expect(page.getByRole('option', { name: /^Entregas/ })).toHaveAttribute('aria-selected', 'true')
  await page.keyboard.press('Enter')
  await expect(page).toHaveURL(/\/entregas$/)
})

test('as Preferências não têm mais a aba GitHub', async ({ page }) => {
  await page.goto('/preferencias')
  await expect(page.getByRole('tab', { name: 'Geral' })).toBeVisible()
  await expect(page.getByRole('tab', { name: 'GitHub' })).toHaveCount(0)
})
