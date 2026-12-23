import { type AutomationInfo } from './automations-support'
import { createBot, headers, remove } from './bots-items-support'
import { expect, test, type Page } from './fixtures'

// O editor de automação (marco 52, tarefa 8): criar e editar pela página, agenda personalizada e tolerância.
// O banco vale para a execução toda: a automação de projeto é apagada no `finally` (o projeto semeado fica).

const PROJECT = 'Loja Demo'

interface Saved { name: string; rrule: string | null; schedule: string | null; missedRunGraceMinutes?: number; bot: unknown }

async function openEditor(page: Page) {
  await page.goto('/automacoes')
  await page.getByRole('button', { name: 'Nova automação' }).click()
  const dialog = page.getByTestId('automation-editor')
  await expect(dialog).toBeVisible()
  await expect(page.getByTestId('editor-title')).toHaveText('Criar automação')
  return dialog
}

/** Escolhe o alvo pelo teclado: abre a lista, busca, Enter. */
async function pickTargetByKeyboard(page: Page, query: string, label: string) {
  const trigger = page.getByTestId('editor-target')
  await trigger.focus()
  await page.keyboard.press('Enter')
  const search = page.getByTestId('editor-target-search')
  await expect(search).toBeFocused()
  await search.fill(query)
  await expect(page.getByTestId('editor-target-option')).toHaveCount(1)
  await page.keyboard.press('Enter')
  await expect(page.getByTestId('editor-target-panel')).toHaveCount(0)
  await expect(trigger).toBeFocused()
  await expect(trigger).toContainText(label)
}

async function pickMenu(page: Page, name: string, option: string) {
  await page.getByRole('button', { name, exact: true }).click()
  await page.getByRole('menuitemradio', { name: option }).click()
}

async function pickChoice(page: Page, field: string, option: string) {
  await page.getByTestId(field).getByRole('radio', { name: option }).click()
}

async function read(page: Page, baseURL: string | undefined, id: string): Promise<Saved> {
  const response = await page.request.get(`/api/automations/${id}`, { headers: headers(baseURL) })
  expect(response.ok(), await response.text()).toBeTruthy()
  return ((await response.json()) as { automation: Saved }).automation
}

async function discard(page: Page, baseURL: string | undefined, id: string | null) {
  if (id) await page.request.delete(`/api/automations/${id}`, { headers: headers(baseURL) })
}

test.describe('editor de automação', () => {
  test.use({ viewport: { width: 1500, height: 900 } })

  test('cria uma automação de bot diária às 08:30, vê no painel e na lista, e edita para dias úteis', async ({ page, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Editor Automações')
    try {
      const dialog = await openEditor(page)
      // Um passo só: as configurações ficam abaixo das instruções, na mesma coluna.
      const prompt = await page.getByTestId('editor-prompt').boundingBox()
      const settings = await page.getByTestId('editor-settings').boundingBox()
      expect(settings!.y).toBeGreaterThan(prompt!.y + prompt!.height - 1)

      // Sem nome ou sem prompt, o diálogo avisa e não fecha.
      await pickTargetByKeyboard(page, 'Bot Editor', `Bot, ${bot.name}`)
      await page.getByTestId('editor-save').click()
      await expect(page.getByTestId('editor-name-field').getByRole('alert')).toHaveText('Dê um nome à automação.')
      await page.getByTestId('editor-name').fill('Resumo matinal do editor')
      await page.getByTestId('editor-save').click()
      await expect(page.getByTestId('editor-prompt-field').getByRole('alert')).toHaveText('Diga o que ela deve fazer.')
      await page.getByTestId('editor-prompt').fill('Resuma as novidades do dia')

      await expect(page.getByTestId('editor-cadence').getByRole('radio', { name: 'Todo dia' })).toBeChecked()
      await page.getByTestId('editor-time').fill('08:30')
      await expect(page.getByTestId('editor-next')).toContainText('Todo dia às 08:30. A próxima execução será')
      await expect(page.getByTestId('editor-footer')).toHaveText('Depois de salva, roda sozinha até ser pausada.')
      await page.getByTestId('editor-save').click()

      await expect(dialog).toHaveCount(0)
      await expect(page.getByTestId('notice-text')).toHaveText('Automação salva.')
      await expect(page).toHaveURL(/\/automacoes\?automation=/)
      const detail = page.getByTestId('automation-detail')
      await expect(detail).toContainText('Resumo matinal do editor')
      await expect(page.getByTestId('automation-detail-line')).toContainText('Todo dia às 08:30')
      const id = new URL(page.url()).searchParams.get('automation')!

      // No painel do bot e na lista.
      await page.goto(`/bots/${bot.id}`)
      const row = page.getByTestId('bot-automations').getByTestId('automation-row')
      await expect(row.getByTestId('automation-name')).toHaveText('Resumo matinal do editor')
      await page.goto('/automacoes')
      const listed = page.getByTestId('automation-list').getByTestId('automation-row').filter({ hasText: 'Resumo matinal do editor' })
      await expect(listed.getByTestId('automation-schedule')).toContainText('08:30')

      // Editar: o alvo não troca, a cadência vira dias úteis e o horário continua.
      await listed.getByTestId('automation-name').click()
      await page.getByTestId('automation-edit').click()
      await expect(page.getByTestId('editor-title')).toHaveText('Editar automação')
      await expect(page.getByTestId('editor-target')).toBeDisabled()
      await expect(page.getByTestId('editor-name')).toHaveValue('Resumo matinal do editor')
      await expect(page.getByTestId('editor-time')).toHaveValue('08:30')
      await pickChoice(page, 'editor-cadence', 'Dias úteis')
      await expect(page.getByTestId('editor-time')).toHaveValue('08:30')
      await page.getByTestId('editor-save').click()
      await expect(page.getByTestId('notice-text')).toHaveText('Automação alterada.')
      await expect(page.getByTestId('automation-detail-line')).toContainText('Dias úteis')
      await expect(page.getByTestId('automation-detail-line')).toContainText('08:30')
      const saved = await read(page, baseURL, id)
      expect(saved.rrule).toBe('FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR;BYHOUR=8;BYMINUTE=30')
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })

  test('cria uma automação de projeto de hora em hora e, com "Sem tolerância", salva sem erro', async ({ page, baseURL }) => {
    let hourly: string | null = null
    let strict: string | null = null
    try {
      const dialog = await openEditor(page)
      await page.getByTestId('editor-target').click()
      await page.getByTestId('editor-target-search').fill('loja')
      await page.getByTestId('editor-target-option').filter({ hasText: PROJECT }).click()
      await expect(page.getByTestId('editor-target')).toContainText(PROJECT)
      // Os campos de projeto aparecem e os de bot somem.
      await expect(page.getByTestId('editor-project-fields')).toBeVisible()
      await expect(page.getByTestId('editor-bot-fields')).toHaveCount(0)
      await expect(page.getByTestId('editor-grace')).toContainText('12 horas')
      await page.getByTestId('editor-name').fill('Varredura horária do editor')
      await page.getByTestId('editor-prompt').fill('Confira o estado do projeto')
      await pickChoice(page, 'editor-cadence', 'A cada hora')
      await page.getByTestId('editor-minute').fill('15')
      await page.getByTestId('editor-save').click()
      await expect(dialog).toHaveCount(0)
      await expect(page.getByTestId('notice-text')).toHaveText('Automação salva.')
      await expect(page.getByTestId('automation-detail-line')).toContainText(PROJECT)
      hourly = new URL(page.url()).searchParams.get('automation')
      expect((await read(page, baseURL, hourly!)).rrule).toBe('FREQ=HOURLY;BYMINUTE=15')

      // "Sem tolerância" não pode dar erro.
      await openEditor(page)
      await page.getByTestId('editor-target').click()
      await page.getByTestId('editor-target-option').filter({ hasText: PROJECT }).click()
      await page.getByTestId('editor-name').fill('Sem tolerância do editor')
      await page.getByTestId('editor-prompt').fill('Rode sem esperar por horários perdidos')
      await pickMenu(page, 'Se perder o horário', 'Sem tolerância')
      await expect(page.getByTestId('editor-grace')).toContainText('Sem tolerância')
      await page.getByTestId('editor-save').click()
      await expect(page.getByTestId('editor-error')).toHaveCount(0)
      await expect(page.getByTestId('automation-editor')).toHaveCount(0)
      await expect(page.getByTestId('notice-text')).toHaveText('Automação salva.')
      strict = new URL(page.url()).searchParams.get('automation')
      expect((await read(page, baseURL, strict!)).missedRunGraceMinutes).toBe(0)
    } finally {
      await discard(page, baseURL, hourly)
      await discard(page, baseURL, strict)
    }
  })

  test('uma agenda que o editor não desenha aparece como "Agenda personalizada" e sobrevive à troca do nome', async ({ page, baseURL }) => {
    const bot = await createBot(page, baseURL, 'Bot Agenda Personalizada')
    try {
      const rrule = 'FREQ=WEEKLY;BYDAY=MO,WE,FR;BYHOUR=9;BYMINUTE=0'
      const created = await page.request.post('/api/automations', {
        headers: headers(baseURL),
        data: {
          name: 'Segunda quarta sexta', prompt: 'Rode três vezes por semana', rrule, dtstart: Date.now(),
          timezone: 'America/Sao_Paulo', enabled: true, bot: { botId: bot.id, runsIn: 'new' },
        },
      })
      expect(created.status(), await created.text()).toBe(201)
      const { automation } = (await created.json()) as { automation: AutomationInfo }

      await page.goto(`/automacoes?automation=${automation.id}`)
      await page.getByTestId('automation-edit').click()
      await expect(page.getByTestId('editor-cadence').getByRole('radio', { name: 'Agenda personalizada' })).toBeChecked()
      await expect(page.getByTestId('editor-custom-rule')).toHaveText(rrule)
      await page.getByTestId('editor-name').fill('Segunda quarta sexta renomeada')
      await page.getByTestId('editor-save').click()
      await expect(page.getByTestId('notice-text')).toHaveText('Automação alterada.')
      await expect(page.getByTestId('automation-detail')).toContainText('Segunda quarta sexta renomeada')
      const saved = await read(page, baseURL, automation.id)
      expect(saved.name).toBe('Segunda quarta sexta renomeada')
      expect(saved.rrule).toBe(rrule)
    } finally {
      await remove(page, baseURL, bot.id)
    }
  })

  test('em tela estreita os botões continuam à vista e Esc fecha', async ({ page }) => {
    await page.setViewportSize({ width: 520, height: 800 })
    await openEditor(page)
    await expect(page.getByTestId('editor-save')).toBeInViewport()
    // Esc fecha o diálogo.
    await page.keyboard.press('Escape')
    await expect(page.getByTestId('automation-editor')).toHaveCount(0)
  })
})
