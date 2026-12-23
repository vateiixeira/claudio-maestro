import type { Page } from '@playwright/test'
import { expect, test } from './fixtures'

// The fake agent scripts a model swap when the message asks for it (`model_switch_turn`).
// The conversations live in "Sem projeto": the file name keeps it after scratch-conversation,
// which expects to find none there.

const NOTICE = 'O filtro de segurança do Opus 5.6 barrou esta mensagem (cibersegurança). A sessão continua no Opus 4.8.'

const main = (page: Page) => page.getByRole('main')
const modelButton = (page: Page) => page.getByRole('button', { name: /^Modelo:/ })
const back = (page: Page) => page.getByTestId('model-switch-return')

async function startConversation(page: Page, prompt: string) {
  // Focusing a composer loads the command catalog through an agent, which this server refuses.
  await page.route(/\/api\/(?:projects\/\d+|sessions\/[0-9a-f-]+)\/commands$/, (route) =>
    route.fulfill({ json: [] }),
  )
  await page.goto('/inbox')
  await page.getByTestId('nav-new').click()
  const modal = page.getByTestId('new-conversation-modal')
  await modal.getByTestId('nc-project').selectOption({ label: 'Sem projeto' })
  await modal.getByTestId('nc-prompt').fill(prompt)
  await modal.getByRole('button', { name: 'Iniciar conversa' }).click()
  await expect(page).toHaveURL(/\/sessions\/[0-9a-f-]+$/)
  await expect(page.getByTestId('user-message')).toHaveText(prompt)
}

function patches(page: Page) {
  const bodies: unknown[] = []
  page.on('request', (request) => {
    if (request.method() === 'PATCH' && /\/api\/sessions\/[0-9a-f-]+$/.test(request.url())) {
      bodies.push(request.postDataJSON())
    }
  })
  return bodies
}

async function expectSwitched(page: Page) {
  await expect(main(page).getByText(NOTICE)).toHaveCount(1)
  await expect(main(page).getByText('Resposta do modelo substituto.', { exact: true })).toBeVisible()
  await expect(modelButton(page)).toHaveAccessibleName('Modelo: Opus 4.8')
  await expect(back(page)).toHaveAccessibleName('Voltar para Opus 5.6')
  for (const gone of ['Trecho que o filtro vai retirar', 'Este pedaço também sai', 'echo retirado']) {
    await expect(main(page).getByText(gone)).toHaveCount(0)
  }
}

async function expectReturned(page: Page, label: string) {
  await expect(back(page)).toHaveCount(0)
  await expect(modelButton(page)).toHaveAccessibleName(label)
  // The notice is part of the history and stays.
  await expect(main(page).getByText(NOTICE)).toHaveCount(1)
}

test('troca de modelo: avisa, tira o trecho, sobrevive ao recarregar e volta pelo teclado', async ({ page }) => {
  const sent = patches(page)
  await startConversation(page, 'simular troca de modelo')
  await expectSwitched(page)

  await page.reload()
  await expectSwitched(page)

  await back(page).focus()
  await page.keyboard.press('Enter')
  await expectReturned(page, 'Modelo: Default (recommended)')
  expect(sent).toEqual([{ model: 'default' }])

  await page.reload()
  await expectReturned(page, 'Modelo: Default (recommended)')
})

test('troca de modelo: reescolher no menu o mesmo modelo também volta', async ({ page }) => {
  const sent = patches(page)
  await startConversation(page, 'simular troca de modelo')
  await expectSwitched(page)

  await modelButton(page).click()
  await page.getByRole('menuitemradio', { name: /^Default/ }).click()
  await expectReturned(page, 'Modelo: Default (recommended)')
  expect(sent).toEqual([{ model: 'default' }])
})

test('troca de modelo: escolher um terceiro modelo encerra a troca', async ({ page }) => {
  await startConversation(page, 'simular troca de modelo')
  await expectSwitched(page)

  await modelButton(page).click()
  await page.getByRole('menuitemradio', { name: /^Haiku/ }).first().click()
  await expectReturned(page, 'Modelo: Haiku')
})

test('troca de modelo: reescolher raciocínio e permissões atuais não manda nada', async ({ page }) => {
  const sent = patches(page)
  await startConversation(page, 'simular troca de modelo')
  await expectSwitched(page)

  await page.getByRole('button', { name: /^Permissões:/ }).click()
  await page.getByRole('menuitemradio', { checked: true }).click()
  await expect(page.getByRole('menu')).toHaveCount(0)

  await page.getByRole('button', { name: /^Raciocínio:/ }).click()
  await page.getByRole('menuitemradio').first().click()
  await expect.poll(() => sent.length).toBe(1)
  await page.getByRole('button', { name: /^Raciocínio:/ }).click()
  await page.getByRole('menuitemradio', { checked: true }).click()
  await expect(page.getByRole('menu')).toHaveCount(0)

  // Only the real change of reasoning went out, and the swap is still on.
  expect(sent).toHaveLength(1)
  expect(Object.keys(sent[0] as object)).toEqual(['effort'])
  await expect(back(page)).toBeVisible()
})

test('troca no subagente: avisa sem mudar o modelo da sessão', async ({ page }) => {
  await startConversation(page, 'simular troca de modelo no subagente')
  await expect(main(page).getByText('O subagente terminou.', { exact: true })).toBeVisible()
  await expect(main(page).getByText(/subagente.*(filtro de segurança)|filtro de segurança.*subagente/i)).toBeVisible()
  await expect(main(page).getByText('Trecho do subagente que o filtro retira.')).toHaveCount(0)
  await expect(back(page)).toHaveCount(0)
  await expect(modelButton(page)).not.toHaveAccessibleName('Modelo: Opus 4.8')
})

test('recusa sem substituto: aviso de erro, sem botão de volta', async ({ page }) => {
  await startConversation(page, 'simular recusa sem substituto')
  await expect(main(page).getByText(/filtro de segurança do Opus 5\.6/i)).toBeVisible()
  await expect(back(page)).toHaveCount(0)
  await expect(modelButton(page)).toHaveAccessibleName('Modelo: Default (recommended)')
})

test('modelo indisponível: avisa, sem botão de volta', async ({ page }) => {
  await startConversation(page, 'simular modelo indisponível')
  await expect(main(page).getByText('O Opus 5.6 não está disponível agora. O Opus 4.8 responde no lugar.')).toBeVisible()
  await expect(main(page).getByText('Resposta do modelo substituto.', { exact: true })).toBeVisible()
  await expect(back(page)).toHaveCount(0)
})

test('troca de modelo: com um modelo escolhido na sessão, volta para ele', async ({ page }) => {
  await startConversation(page, 'Primeira mensagem comum')
  await expect(main(page).getByText('Resposta de teste: Primeira mensagem comum', { exact: true })).toBeVisible()
  await modelButton(page).click()
  await page.getByRole('menuitemradio', { name: /^Haiku/ }).first().click()
  await expect(modelButton(page)).toHaveAccessibleName(/^Modelo: Haiku/)
  const chosen = (await modelButton(page).getAttribute('aria-label'))!

  await page.getByRole('combobox', { name: 'Mensagem para a sessão' }).fill('simular troca de modelo')
  await page.getByRole('button', { name: 'Enviar' }).click()
  await expect(modelButton(page)).toHaveAccessibleName('Modelo: Opus 4.8')

  const sent = patches(page)
  await back(page).click()
  await expectReturned(page, chosen)
  expect(sent).toHaveLength(1)
  expect(sent[0]).not.toEqual({ model: 'default' })
})
