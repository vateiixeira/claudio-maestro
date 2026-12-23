import { expect, test as base, type Locator, type Page } from '@playwright/test'

// Every test fails when the page logs an error or throws, even if its own checks pass.
export const test = base.extend<{ consoleErrors: string[] }>({
  consoleErrors: [
    async ({ page }, use) => {
      const errors: string[] = []
      page.on('console', (message) => {
        if (message.type() === 'error') errors.push(message.text())
      })
      page.on('pageerror', (error) => errors.push(error.message))
      await use(errors)
      expect(errors, 'erros no console do navegador').toEqual([])
    },
    { auto: true },
  ],
})

export { expect }

/** "Criar", in the header, and its first item: the new conversation. */
export async function openNewConversation(page: Page) {
  await page.getByTestId('create-menu').click()
  await page.getByTestId('nav-new').click()
}

/** On a narrow window the bar at the bottom has the main screens; "Mais" raises the sheet with everything else. */
export async function openMoreSheet(page: Page): Promise<Locator> {
  await page.getByTestId('nav-more').click()
  const sheet = page.getByRole('dialog', { name: 'Mais', exact: true })
  await expect(sheet).toBeVisible()
  return sheet
}

export async function openSessionSearch(page: Page): Promise<Locator> {
  const toggle = page.getByTestId('search-toggle')
  const input = page.getByTestId('search-input')
  await expect(toggle).toBeAttached()
  if (!await input.isVisible()) {
    if (await toggle.isVisible()) await toggle.click()
    else await page.keyboard.press('Control+k')
  }
  await expect(input).toBeVisible()
  return input
}

/** Select the seed by its data, so tests of a feature do not depend on duplicate or collapsed sidebar rows. */
export async function openSeededSession(page: Page, title = 'Explique a estrutura do projeto'): Promise<string> {
  const response = await page.request.get('/api/sessions', { headers: { 'X-Maestro': '1' } })
  expect(response.ok()).toBeTruthy()
  const sessions = await response.json() as { session_id: string; title: string }[]
  const session = sessions.find((item) => item.title === title)
  expect(session, `conversa semeada: ${title}`).toBeDefined()
  await page.goto(`/sessions/${session!.session_id}`)
  return session!.session_id
}
