import { expect, test } from './fixtures'

test.use({ viewport: { width: 390, height: 844 } })

test('no celular as Preferências abrem na lista de assuntos e cada um tem a volta', async ({ page }) => {
  await page.goto('/preferencias')
  await expect(page.getByRole('heading', { name: 'Preferências', level: 1 })).toBeVisible()
  await expect(page.getByRole('tab')).toHaveCount(9)
  await expect(page.getByRole('tabpanel')).toBeHidden()

  await page.getByTestId('tab-general').click()
  await expect(page).toHaveURL(/aba=geral/)
  await expect(page.locator('#pref-days')).toBeVisible()
  await expect(page.getByTestId('tab-general')).toBeHidden()

  await page.getByTestId('preferences-back').click()
  await expect(page).toHaveURL(/\/preferencias$/)
  await expect(page.getByTestId('tab-appearance')).toBeVisible()

  // The browser's own back also returns to the list.
  await page.getByTestId('tab-appearance').click()
  await expect(page.getByTestId('theme-option').first()).toBeVisible()
  await page.goBack()
  await expect(page.getByTestId('tab-appearance')).toBeVisible()
})

test('no celular a barra de salvar aparece só depois de mudar algo', async ({ page }) => {
  await page.goto('/preferencias?aba=geral')
  const days = page.locator('#pref-days')
  await expect(days).toBeEnabled()
  await expect(page.getByTestId('save-bar')).toHaveCount(0)
  const before = await days.inputValue()
  await days.fill(before === '9' ? '8' : '9')
  await expect(page.getByTestId('save')).toBeInViewport()
  await page.getByTestId('save-discard').click()
  await expect(days).toHaveValue(before)
  await expect(page.getByTestId('save-bar')).toHaveCount(0)
})

for (const aba of ['geral', 'aparencia', 'conversas', 'etiquetas', 'agente', 'orquestracao', 'bots', 'execucao', 'notificacoes']) {
  test(`no celular o assunto ${aba} não rola na horizontal`, async ({ page }) => {
    await page.goto(`/preferencias?aba=${aba}`)
    await expect(page.getByRole('tabpanel').getByRole('heading', { level: 2 }).first()).toBeVisible()
    const overflow = await page.locator('main').evaluate((el) => el.scrollWidth - el.clientWidth)
    expect(overflow).toBe(0)
  })
}
