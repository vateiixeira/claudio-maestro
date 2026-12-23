import { expect, openNewConversation, test } from './fixtures'

test('a coluna começa nas conversas e mantém os estados na linha', async ({ page }) => {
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
  const sidebar = page.getByRole('complementary', { name: 'Bots e conversas' })
  const row = sidebar.getByTestId('project-session').filter({ hasText: 'Explique a estrutura do projeto' })
  await expect(row.getByTestId('row-status')).toHaveText('Rodando')
  await expect(row.getByTestId('row-activity')).toHaveCount(0)
  expect((await row.boundingBox())!.height).toBeLessThanOrEqual(30)
  const first = sidebar.getByTestId('project-session').first()
  // The Bots section header (about 32 px, by design) and the app's own header sit above the first conversation.
  expect((await first.boundingBox())!.y).toBeLessThan(220)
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

  // While the dialog of a new conversation is up, Ctrl K does not open the search under it.
  await openNewConversation(page)
  const modal = page.getByTestId('new-conversation-modal')
  await expect(modal).toBeVisible()
  await page.keyboard.press('Control+k')
  await expect(page.getByTestId('search-input')).toHaveCount(0)
  await modal.getByTestId('nc-close').click()
  await page.keyboard.press('Control+k')
  await expect(page.getByTestId('search-input')).toBeFocused()
})
