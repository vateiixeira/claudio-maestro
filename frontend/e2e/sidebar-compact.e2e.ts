import { expect, test } from './fixtures'

test('o trilho libera o topo, mantém os estados na linha e dá acesso à busca por teclado', async ({ page }) => {
  await page.addInitScript(() => {
    localStorage.setItem('maestro:sidebar-width', '240')
    // Without bots the Bots section shows an invitation card, which would push the conversations down: dismiss it ("Pular").
    localStorage.setItem('maestro:sidebar-bots-skip', '1')
  })
  await page.route(/\/api\/projects\/\d+\/sessions(?:\?.*)?$/, async (route) => {
    const response = await route.fetch()
    const sessions = await response.json()
    for (const session of sessions) {
      if (session.title === 'Explique a estrutura do projeto') {
        Object.assign(session, { display_state: 'running', state: 'running', last_action: 'Atividade do teste' })
      }
      if (session.title === 'Liste as tarefas pendentes') {
        Object.assign(session, {
          display_state: 'waiting', state: 'awaiting_decision', pending_kind: 'question',
          mark: 'on_hold', mark_until: Math.floor(Date.now() / 1000) + 86400, priority: true,
          worktree_name: 'tarefas', closure_verdict: 'incomplete',
        })
      }
    }
    await route.fulfill({ response, json: sessions })
  })
  await page.goto('/inicio')
  const sidebar = page.getByRole('navigation', { name: 'Navegação', exact: true })
  const rail = sidebar.getByTestId('navigation-rail')
  await expect(rail.getByRole('link', { name: 'Início', exact: true })).toHaveAttribute('aria-current', 'page')
  await expect(rail.getByRole('link', { name: 'Projetos', exact: true })).toBeVisible()
  const row = sidebar.getByTestId('project-session').filter({ hasText: 'Explique a estrutura do projeto' })
  await expect(row.getByTestId('row-status')).toHaveText('Rodando')
  await expect(row.getByTestId('row-activity')).toHaveCount(0)
  expect((await row.boundingBox())!.height).toBeLessThanOrEqual(30)
  const first = sidebar.getByTestId('project-session').first()
  // The Bots section header (about 32 px, by design) sits above the first conversation.
  expect((await first.boundingBox())!.y).toBeLessThan(160)
  const heading = (await sidebar.getByRole('heading', { name: 'Conversas abertas' }).boundingBox())!
  const addProject = (await sidebar.getByRole('link', { name: 'Novo projeto' }).boundingBox())!
  expect(Math.abs(heading.y + heading.height / 2 - (addProject.y + addProject.height / 2))).toBeLessThan(2)
  const detailed = sidebar.getByTestId('project-session').filter({ hasText: 'Liste as tarefas pendentes' })
  await expect(detailed.getByTestId('row-details')).toBeVisible()
  await expect(detailed.getByTestId('row-details')).toHaveAttribute('title', /Em espera.*Prioridade.*worktree tarefas/)
  const title = (await detailed.getByTestId('row-title').boundingBox())!
  const state = (await detailed.getByTestId('row-status').boundingBox())!
  const bounds = (await detailed.boundingBox())!
  expect(title.width).toBeGreaterThan(30)
  expect(state.x + state.width).toBeLessThanOrEqual(bounds.x + bounds.width)

  await expect(sidebar.getByTestId('search-input')).toBeHidden()
  await page.keyboard.press('Control+k')
  await expect(sidebar.getByRole('searchbox', { name: 'Procurar sessões' })).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(sidebar.getByTestId('search-input')).toBeHidden()
  await expect(sidebar.getByTestId('search-toggle')).toBeFocused()
  await page.keyboard.press('Control+k')
  await expect(sidebar.getByTestId('search-input')).toBeFocused()
  await page.keyboard.press('Tab')
  await expect(sidebar.getByTestId('nav-new')).toBeFocused()
  await expect(sidebar.getByTestId('search-input')).toBeHidden()
  await page.keyboard.press('Enter')
  const modal = page.getByTestId('new-conversation-modal')
  await expect(modal).toBeVisible()
  await page.keyboard.press('Control+k')
  await expect(sidebar.getByTestId('search-input')).toBeHidden()
  await modal.getByTestId('nc-close').click()

  const tools = rail.getByTestId('nav-tools-toggle')
  await tools.press('Enter')
  await expect(rail.getByRole('link', { name: 'Painel', exact: true })).toBeVisible()
  await rail.getByRole('link', { name: 'Painel', exact: true }).click()
  await expect(page).toHaveURL(/\/dashboard$/)
  await expect(rail.getByRole('link', { name: 'Painel', exact: true })).toBeHidden()
})
