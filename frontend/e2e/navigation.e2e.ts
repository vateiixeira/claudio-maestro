import { expect, test, openNavigationGroup } from './fixtures'

test('a raiz leva ao Início e a navegação lateral abre cada tela', async ({ page }) => {
  await page.goto('/')
  await expect(page).toHaveURL(/\/inicio$/)
  await expect(page.getByRole('heading', { name: 'Início', level: 1 })).toBeVisible()

  const nav = page.getByRole('navigation', { name: 'Navegação' })

  await openNavigationGroup(page, 'Mais ferramentas')
  await nav.getByTestId('nav-dashboard').click()
  await expect(page).toHaveURL(/\/dashboard$/)
  await expect(page.getByRole('heading', { name: 'Painel', level: 1 })).toBeVisible()

  await openNavigationGroup(page, 'Mais ferramentas')
  await nav.getByTestId('nav-conversations').click()
  await expect(page).toHaveURL(/\/sessions$/)
  await expect(page.getByRole('heading', { name: 'Conversas', level: 1 })).toBeVisible()

  await openNavigationGroup(page, 'Mais ferramentas')
  await nav.getByTestId('nav-deliveries').click()
  await expect(page).toHaveURL(/\/entregas$/)
  await expect(page.getByLabel('Dia anterior')).toBeVisible()

  await nav.getByTestId('preferences').click()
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

  const nav = page.getByRole('navigation', { name: 'Navegação' })
  await expect(nav.getByRole('link', { name: 'Agentes' })).toHaveCount(0)
  await expect(nav.getByRole('link', { name: 'Tarefas' })).toHaveCount(0)

  await page.goto('/inbox')
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible()
  await page.waitForLoadState('networkidle')
  expect(orgCalls, 'chamadas a endpoints do org').toEqual([])
})

test('em celular a gaveta de navegação abre e leva a outra tela', async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 800 })
  await page.goto('/inicio')
  await page.getByRole('button', { name: 'Abrir navegação' }).click()
  const nav = page.getByRole('dialog', { name: 'Navegação' })
  await expect(nav).toBeVisible()
  await expect(nav.getByRole('link', { name: 'Agentes' })).toHaveCount(0)
  await nav.getByRole('link', { name: 'Projetos', exact: true }).click()
  await expect(page).toHaveURL(/\/projects$/)
  await expect(page.getByRole('heading', { name: 'Projetos', level: 1 })).toBeVisible()
  await expect(page.getByRole('dialog', { name: 'Navegação' })).toHaveCount(0)
})

test('as Preferências não têm mais a aba GitHub', async ({ page }) => {
  await page.goto('/preferencias')
  await expect(page.getByRole('tab', { name: 'Geral' })).toBeVisible()
  await expect(page.getByRole('tab', { name: 'GitHub' })).toHaveCount(0)
})
