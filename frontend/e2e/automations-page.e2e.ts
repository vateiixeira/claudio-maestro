import { createAutomation } from './automations-support'
import { createBot, headers, remove } from './bots-items-support'
import { expect, test } from './fixtures'

// A página Automações: lista, detalhe e a entrada pela barra lateral (marco 52, tarefa 6).
// Cada teste cria o próprio bot (e as automações dele somem com ele). A confirmação de Apagar vale para a execução toda:
// o teste garante que ela está ligada antes de apagar.

test.describe('página de automações', () => {
  test.use({ viewport: { width: 1500, height: 900 } })

  test('lista, busca, filtro, detalhe, Retomar, Rodar agora, copiar as instruções e Apagar', async ({ page, baseURL, context }) => {
    await context.grantPermissions(['clipboard-read', 'clipboard-write'])
    await page.request.put('/api/bots/settings', { headers: headers(baseURL), data: { confirm_delete_automation: true } })
    const bot = await createBot(page, baseURL, 'Bot Página Automações')
    try {
      await createAutomation(page, baseURL, bot, 'Alfa relatório semanal', { enabled: true, prompt: 'Monte o relatório da semana' })
      const beta = await createAutomation(page, baseURL, bot, 'Beta limpeza pausada', { enabled: false, prompt: 'Limpe a pasta temporária' })

      // Entrada pelo trilho da barra lateral.
      await page.goto('/inicio')
      await page.getByTestId('navigation-rail').getByTestId('nav-automations').click()
      await expect(page).toHaveURL(/\/automacoes$/)
      await expect(page.getByTestId('automations-page')).toBeVisible()

      const list = page.getByTestId('automation-list')
      const rows = list.getByTestId('automation-row')
      const rowOf = (name: string) => rows.filter({ hasText: name })
      await expect(rowOf('Alfa relatório semanal').getByTestId('automation-schedule')).toContainText('Todo dia às 18:30')
      await expect(list.locator('[data-group="active"]').getByText('Alfa relatório semanal')).toBeVisible()
      await expect(list.locator('[data-group="paused"]').getByText('Beta limpeza pausada')).toBeVisible()
      await expect(rowOf('Beta limpeza pausada').getByTestId('automation-next')).toHaveText('Pausada')

      // Busca pelo nome; limpar a busca traz tudo de volta.
      const search = page.getByTestId('automation-search')
      await search.fill('limpeza')
      await expect(rows).toHaveCount(1)
      await expect(rowOf('Beta limpeza pausada')).toBeVisible()
      await search.fill('zzz-nada')
      await expect(page.getByTestId('automations-empty')).toContainText('Nenhuma automação combina com a busca')
      await search.fill('')
      await expect(rowOf('Alfa relatório semanal')).toBeVisible()

      // Filtro Pausadas.
      const paused = page.locator('[data-filter="state-paused"]')
      await paused.click()
      await expect(paused).toHaveAttribute('aria-pressed', 'true')
      await expect(rowOf('Alfa relatório semanal')).toHaveCount(0)
      await expect(rowOf('Beta limpeza pausada')).toBeVisible()
      // O filtro fica no endereço: recarregar não o perde.
      await expect(page).toHaveURL(/estado=paused/)
      await page.reload()
      await expect(paused).toHaveAttribute('aria-pressed', 'true')
      await expect(rowOf('Alfa relatório semanal')).toHaveCount(0)

      // A chave da linha retoma ali mesmo, e o aviso desfaz.
      const rowSwitch = rowOf('Beta limpeza pausada').getByTestId('automation-row-switch')
      await rowSwitch.click()
      await expect(page.getByTestId('notice-text')).toHaveText('Beta limpeza pausada: ativa de novo.')
      await page.getByTestId('notice-action').click()
      await expect(rowOf('Beta limpeza pausada').getByTestId('automation-next')).toHaveText('Pausada')

      // Detalhe da automação pausada.
      await rowOf('Beta limpeza pausada').getByTestId('automation-name').click()
      await expect(page).toHaveURL(new RegExp(`automation=${beta.id}`))
      const detail = page.getByTestId('automation-detail')
      await expect(detail).toContainText('Beta limpeza pausada')
      await expect(page.getByTestId('automation-detail-state')).toHaveText('Pausada')
      await expect(page.getByTestId('detail-prompt')).toContainText('Limpe a pasta temporária')
      await expect(page.getByTestId('health-last')).toHaveText('Ainda não rodou')

      // Retomar.
      await page.getByTestId('automation-toggle').click()
      await expect(page.getByTestId('automation-detail-state')).toHaveText('Ativa')
      await expect(page.getByTestId('automation-toggle')).toHaveText('Pausar')

      // Rodar agora: a execução entra nas recentes e a última deixa de ser "Ainda não rodou".
      await page.getByTestId('automation-run-now').click()
      await expect(page.getByTestId('recent-run')).toHaveCount(1)
      await expect(page.getByTestId('health-last')).not.toHaveText('Ainda não rodou')

      // Copiar as instruções.
      await page.getByTestId('prompt-copy').click()
      await expect(page.getByTestId('prompt-copy-status')).toHaveText('Copiado')
      expect(await page.evaluate(() => navigator.clipboard.readText())).toBe('Limpe a pasta temporária')

      // Apagar pelo menu pergunta; confirmar volta à lista, sem a automação.
      await page.getByTestId('automation-actions').click()
      await page.getByRole('menuitem', { name: 'Apagar automação' }).click()
      await page.getByTestId('confirm-ok').click()
      await expect(page).toHaveURL(/\/automacoes(\?.*)?$/)
      await expect(page).not.toHaveURL(/automation=/)
      await expect(page.getByTestId('automation-list')).toBeVisible()
      await expect(rowOf('Beta limpeza pausada')).toHaveCount(0)
      expect((await page.request.get(`/api/automations/${beta.id}`, { headers: headers(baseURL) })).status()).toBe(404)
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })

  test('"Todas as N automações" do painel abre a lista filtrada pelo bot', async ({ page, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Todas Automações')
    const other = await createBot(page, baseURL, 'Bot Outro Automações')
    try {
      for (let n = 1; n <= 6; n += 1) {
        await createAutomation(page, baseURL, bot, `Do bot número ${n}`, { enabled: n !== 6 })
      }
      await createAutomation(page, baseURL, other, 'Do outro bot', { enabled: true })

      await page.goto(`/bots/${bot.id}`)
      const group = page.getByTestId('bot-automations')
      await expect(group.getByTestId('automation-row')).toHaveCount(5)
      const all = group.getByTestId('automations-all')
      await expect(all).toHaveText('Todas as 6 automações, 1 pausada')
      await all.click()

      await expect(page).toHaveURL(new RegExp(`/automacoes\\?bot=${bot.id}`))
      await expect(page.getByTestId('filter-bot')).toContainText('Bot: Bot Todas Automações')
      const rows = page.getByTestId('automation-list').getByTestId('automation-row')
      await expect(rows).toHaveCount(6)
      await expect(page.getByTestId('automation-list').getByText('Do outro bot')).toHaveCount(0)

      // Tirar a pílula do bot mostra as automações dos dois.
      await page.getByTestId('filter-bot-remove').click()
      await expect(page.getByTestId('automation-list').getByText('Do outro bot')).toBeVisible()
    } finally {
      await remove(page, baseURL, bot.id, other.id)
    }
  })
})
