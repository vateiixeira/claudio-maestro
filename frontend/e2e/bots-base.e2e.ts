import { expect, test } from './fixtures'

const HEADERS = { 'X-Maestro': '1' }

test('a conversa de um bot aparece no Início com o nome do bot e abre a tela do bot', async ({ page, baseURL }) => {
  const headers = { ...HEADERS, Origin: new URL(baseURL!).origin }
  const created = await page.request.post('/api/bots', { headers, data: { name: 'Bot de Teste Base' } })
  expect(created.status()).toBe(201)
  const bot = (await created.json()) as { id: string; name: string; chat_session_id: string }
  const chatId = bot.chat_session_id

  // O banco vale para a execução toda: o bot sai no fim para não aparecer nos specs que listam sessões.
  try {

    // Início: a linha mostra o nome do bot e leva a /bots/:id?chat=...
    await page.goto('/')
    // A barra lateral também lista o chat do bot: a linha do Início é a dos blocos de conversas paradas.
    const row = page.locator('[data-test="start-waiting"], [data-test="start-answered-row"], [data-test="start-running"]').and(page.locator(`a[href="/bots/${bot.id}?chat=${chatId}"]`))
    await expect(row).toBeVisible()
    await expect(row).toContainText('Bot de Teste Base')
    // O mascote fica escondido dos leitores de tela (o nome ao lado já o diz): confere pelo atributo de teste.
    await expect(row.getByTestId('bot-avatar')).toBeVisible()

    await row.click()
    await expect(page).toHaveURL(new RegExp(`/bots/${bot.id}\\?chat=${chatId}$`))
    await expect(page.getByRole('button', { name: 'Abrir a página de Bot de Teste Base' })).toBeVisible()

    // A Inbox também mostra a conversa do bot.
    await page.goto('/inbox?aba=todas')
    await expect(page.locator(`a[data-test="row-link"][href="/bots/${bot.id}?chat=${chatId}"]`)).toBeVisible()

    // /sessions/<id> de uma sessão de bot redireciona para a tela do bot.
    await page.goto(`/sessions/${chatId}`)
    await expect(page).toHaveURL(new RegExp(`/bots/${bot.id}\\?chat=${chatId}$`))
    await expect(page.getByRole('button', { name: 'Abrir a página de Bot de Teste Base' })).toBeVisible()

    // Nenhum projeto lista a conversa do bot.
    const projects = (await (await page.request.get('/api/projects', { headers })).json()) as Array<{ id: number; name: string }>
    expect(projects.length).toBeGreaterThan(0)
    for (const project of projects) {
      await page.goto(`/projects/${project.id}`)
      await expect(page.getByRole('heading', { name: project.name }).first()).toBeVisible()
      // Só a área principal: a barra lateral lista o bot na seção Bots, como deve.
      await expect(page.getByRole('main').locator(`a[href*="${chatId}"]`)).toHaveCount(0)
      await expect(page.getByRole('main').getByText('Bot de Teste Base')).toHaveCount(0)
    }
  } finally {
    // Sai da tela antes: apagar com ela aberta faz a barra lateral reler o bot e o navegador registra um 404.
    await page.goto('about:blank')
    await page.request.delete(`/api/bots/${bot.id}`, { headers })
  }
})
