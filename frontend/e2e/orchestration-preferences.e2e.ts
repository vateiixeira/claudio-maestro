import { expect, test } from './fixtures'

// The backend of the E2E run is the real one, with its own data folder and Claude folder (`scripts/e2e_server.py`),
// so the options and the skill are saved for real. The settings live through the whole run: each test puts them back.
const DEFAULTS = { nested_worker_max_depth: 4, worker_auto_release: true, coordinator_approvals: false }

let headers: Record<string, string>
test.beforeEach(({ baseURL }) => {
  headers = { 'X-Maestro': '1', Origin: baseURL! }
})
test.afterEach(async ({ page }) => {
  const reset = await page.request.put('/api/orchestration/settings', { headers, data: DEFAULTS })
  expect(reset.ok()).toBeTruthy()
})

test('a aba aparece no grupo Agente e mostra os padrões', async ({ page }) => {
  await page.goto('/preferencias?aba=orquestracao')
  const tab = page.getByTestId('tab-orchestration')
  await expect(tab).toHaveText('Orquestração')
  await expect(tab).toHaveAttribute('aria-selected', 'true')
  await expect(page.getByRole('heading', { name: 'Orquestração de agentes' })).toBeVisible()
  await expect(page.locator('#orch-depth')).toHaveValue('4')
  await expect(page.getByRole('switch', { name: 'Fechar workers que terminaram' })).toHaveAttribute('aria-checked', 'true')
  await expect(page.getByRole('switch', { name: 'Deixar o coordenador aprovar permissões dos workers' })).toHaveAttribute('aria-checked', 'false')
  await expect(page.getByText('Numa conversa de projeto, peça ao Claude para orquestrar a tarefa.')).toBeVisible()
})

test('mudar as opções grava na hora e continua depois de recarregar', async ({ page }) => {
  await page.goto('/preferencias?aba=orquestracao')
  const autoRelease = page.getByRole('switch', { name: 'Fechar workers que terminaram' })
  const approvals = page.getByRole('switch', { name: 'Deixar o coordenador aprovar permissões dos workers' })
  await expect(autoRelease).toBeEnabled()

  await autoRelease.click()
  await expect(autoRelease).toHaveAttribute('aria-checked', 'false')
  await approvals.click()
  await expect(approvals).toHaveAttribute('aria-checked', 'true')
  const depth = page.locator('#orch-depth')
  await depth.fill('7')
  await depth.press('Enter')
  await expect.poll(async () => (await (await page.request.get('/api/orchestration/settings', { headers })).json())).toEqual({
    nested_worker_max_depth: 7, worker_auto_release: false, coordinator_approvals: true,
  })

  await page.reload()
  await expect(page.locator('#orch-depth')).toHaveValue('7')
  await expect(page.getByRole('switch', { name: 'Fechar workers que terminaram' })).toHaveAttribute('aria-checked', 'false')
  await expect(page.getByRole('switch', { name: 'Deixar o coordenador aprovar permissões dos workers' })).toHaveAttribute('aria-checked', 'true')
})

test('uma profundidade fora do intervalo mostra o aviso e não grava', async ({ page }) => {
  await page.goto('/preferencias?aba=orquestracao')
  const depth = page.locator('#orch-depth')
  await expect(depth).toBeEnabled()
  for (const value of ['0', '100']) {
    await depth.fill(value)
    await depth.blur()
    await expect(page.getByRole('alert')).toHaveText('A profundidade precisa ser um número inteiro de 1 a 99.')
  }
  const stored = await (await page.request.get('/api/orchestration/settings', { headers })).json()
  expect(stored.nested_worker_max_depth).toBe(4)
  await depth.fill('3')
  await depth.blur()
  await expect(page.getByRole('alert')).toHaveCount(0)
  await expect.poll(async () => (await (await page.request.get('/api/orchestration/settings', { headers })).json()).nested_worker_max_depth).toBe(3)
})

test('instalar a skill grava na pasta do servidor de teste e mostra Instalada.', async ({ page }) => {
  await page.goto('/preferencias?aba=orquestracao')
  const install = page.getByTestId('orch-skill-install')
  await expect(install).toBeVisible()
  // The server of the run keeps its Claude folder in a temporary folder, never in the real one.
  const path = (await page.getByTestId('orch-skill-path').textContent())!
  expect(path).toContain('claude-config')
  expect(path).toMatch(/maestro-orchestration\/SKILL\.md$/)
  await install.click()
  await expect(page.getByTestId('orch-skill-status')).toHaveText('Instalada.')
  await expect(install).toHaveText('Reinstalar')
  const state = await (await page.request.get('/api/orchestration/skill', { headers })).json()
  expect(state).toMatchObject({ installed: true, current: true, path })

  // After reloading the page the skill is still installed: the button offers to reinstall and the path stays in the text.
  await page.reload()
  await expect(page.getByTestId('orch-skill-install')).toHaveText('Reinstalar')
  await expect(page.getByTestId('orch-skill-status')).toHaveText('Instalada.')
  await expect(page.getByTestId('orch-skill-path')).toHaveText(path)
  await expect(page.getByText(`Fica em ${path}.`)).toBeVisible()
})

test('um texto que não é número mostra o aviso e não grava', async ({ page }) => {
  await page.goto('/preferencias?aba=orquestracao')
  const depth = page.locator('#orch-depth')
  await expect(depth).toBeEnabled()
  await depth.fill('')
  await depth.pressSequentially('abc')
  await depth.blur()
  await expect(page.getByRole('alert')).toHaveText('A profundidade precisa ser um número inteiro de 1 a 99.')
  const stored = await (await page.request.get('/api/orchestration/settings', { headers })).json()
  expect(stored.nested_worker_max_depth).toBe(4)
})

test('as abas das Preferências levam de e para a Orquestração', async ({ page }) => {
  await page.goto('/preferencias?aba=orquestracao')
  await expect(page.getByRole('heading', { name: 'Orquestração de agentes' })).toBeVisible()
  await page.getByRole('tab', { name: 'Aparência' }).click()
  await expect(page).toHaveURL(/aba=aparencia/)
  await expect(page.getByRole('heading', { name: 'Orquestração de agentes' })).toHaveCount(0)
  await page.getByTestId('tab-orchestration').click()
  await expect(page).toHaveURL(/aba=orquestracao/)
  await expect(page.getByRole('heading', { name: 'Orquestração de agentes' })).toBeVisible()
})

for (const theme of ['maestro', 'dracula']) {
  test(`a 800 px, no tema ${theme}, a aba não rola na horizontal`, async ({ page }) => {
    await page.addInitScript((id) => { if (id !== 'maestro') localStorage.setItem('maestro:theme', id) }, theme)
    await page.setViewportSize({ width: 800, height: 900 })
    await page.goto('/preferencias?aba=orquestracao')
    await expect(page.getByTestId('orch-skill-path')).toBeVisible()
    if (theme === 'dracula') await expect(page.locator('html')).toHaveAttribute('data-theme', 'dracula')
    const overflow = await page.evaluate(() => {
      const root = document.documentElement
      const wide = [...document.querySelectorAll('*')].filter((el) => el.getBoundingClientRect().right > window.innerWidth + 1)
      return { page: root.scrollWidth - root.clientWidth, wide: wide.map((el) => el.tagName + '.' + el.className).slice(0, 5) }
    })
    expect(overflow).toEqual({ page: 0, wide: [] })
    // A long path breaks inside its own box instead of pushing the page.
    await page.getByTestId('orch-skill-path').evaluate((el) => { el.textContent = '/' + 'pasta-muito-longa-'.repeat(12) + 'SKILL.md' })
    const after = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)
    expect(after).toBe(0)
  })
}
