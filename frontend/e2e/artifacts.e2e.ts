import { createHash } from 'node:crypto'
import { expect, openSeededSession, test } from './fixtures'

const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aWQ0AAAAASUVORK5CYII=', 'base64')

test('abre arquivos de diferentes formatos no scratchpad da conversa', async ({ page, context }) => {
  const files = {
    'clonar_agendas.sql': 'BEGIN;\nSELECT 1;\nCOMMIT;\n',
    'reservas.py': 'print("reservas")\n',
    'regras.versão-123': 'limite = 7\n',
    'agenda.PNG': png,
    'mapa.svg': '<svg xmlns="http://www.w3.org/2000/svg" width="20" height="20"><title>Mapa da loja</title><rect width="20" height="20"/><script>document.querySelector("title").remove()</script></svg>',
    'dados.123': Buffer.from([0, 1, 255]),
  }
  const expectedRoutes = new Map<string, string | Buffer>()
  await context.route('**/api/sessions/*/scratchpad/*', (route) => {
    const body = expectedRoutes.get(new URL(route.request().url()).pathname)
    expect(body).toBeDefined()
    expect(route.request().headers()['x-maestro']).toBe('1')
    return route.fulfill({ contentType: 'application/octet-stream', body })
  })
  await page.route(/\/api\/sessions\/[0-9a-f-]+$/, async (route) => {
    const response = await route.fetch()
    const snapshot = await response.json()
    const paths: string[] = []
    for (const [name, body] of Object.entries(files)) {
      const path = `/tmp/claude-1000/-home-vi-dev-loja/${snapshot.session_id}/scratchpad/${name}`
      const key = createHash('sha256').update(path).digest('hex')
      expectedRoutes.set(`/api/sessions/${snapshot.session_id}/scratchpad/${key}`, body)
      paths.push(path)
    }
    snapshot.items.push({
      type: 'text', id: 'scratchpad-reply', parent_tool_use_id: null,
      text: paths.map((path) => `\`${path}\``).join('\n\n'), streaming: false,
    })
    await route.fulfill({ response, json: snapshot })
  })
  await openSeededSession(page)
  for (const name of Object.keys(files) as (keyof typeof files)[]) {
    const opened = page.waitForEvent('popup')
    await page.getByRole('link').filter({ hasText: `/scratchpad/${name}` }).click()
    const preview = await opened
    await expect(preview.getByRole('heading', { name })).toBeVisible()
    const download = preview.getByRole('link', { name: 'Baixar arquivo' })
    await expect(download).toHaveAttribute('download', name)
    if (name === 'agenda.PNG') {
      const image = preview.getByRole('img', { name })
      await expect.poll(() => image.evaluate((node: HTMLImageElement) => node.naturalWidth)).toBe(1)
    } else if (name === 'mapa.svg') {
      const frame = preview.locator('iframe')
      await expect(frame).toHaveAttribute('sandbox', 'allow-popups allow-popups-to-escape-sandbox')
      await expect(frame.contentFrame().locator('svg')).toBeVisible()
      await expect(frame.contentFrame().locator('svg title')).toHaveText('Mapa da loja')
    } else if (name === 'dados.123') {
      await expect(preview.getByRole('status')).toHaveText('Arquivo disponível para baixar.')
      const downloading = preview.waitForEvent('download')
      await download.click()
      expect((await downloading).suggestedFilename()).toBe(name)
    } else {
      await expect(preview.locator('pre')).toHaveText(files[name])
    }
    await preview.close()
  }
})

test('abre uma prévia HTML da conversa em uma aba isolada do Maestro', async ({ page, context }) => {
  const name = 'Prévia A.html'
  const folder = 'propostas'
  const key = [folder, name].map((part) => createHash('sha256').update(part).digest('hex')).join('.')
  const image = 'Prévia A.png'
  const imageKey = createHash('sha256').update(image).digest('hex')
  const label = 'Ver comparação no navegador'
  await page.route(/\/api\/sessions\/[0-9a-f-]+$/, async (route) => {
    const response = await route.fetch()
    const snapshot = await response.json()
    const reference = JSON.stringify({ path: `/mnt/data/${folder}/${name}`, title: label })
    snapshot.items.push({
      type: 'text', id: 'artifact-reply', parent_tool_use_id: null, text: `![Miniatura da comparação](sandbox:/mnt/data/Pr%C3%A9via%20A.png)\n\nvisualize${reference}`, streaming: false,
    })
    await route.fulfill({ response, json: snapshot })
  })
  await context.route(`**/api/artifacts/${key}`, (route) => {
    expect(route.request().headers()['x-maestro']).toBe('1')
    return route.fulfill({
      contentType: 'application/octet-stream',
      body: '<!doctype html><h1>Veja as três opções</h1><noscript><details><summary>Fila por prioridade</summary><p>Nove conversas visíveis.</p></details></noscript><script>document.body.textContent = "Script executado"</script>',
    })
  })
  await context.route(`**/api/artifacts/${imageKey}`, (route) => route.fulfill({
    contentType: 'application/octet-stream',
    body: png,
  }))
  await openSeededSession(page)
  const inline = page.getByRole('img', { name: 'Miniatura da comparação' })
  await expect(inline).toHaveAttribute('src', /^blob:/)
  await expect.poll(() => inline.evaluate((node: HTMLImageElement) => node.naturalWidth)).toBe(1)
  const imageOpened = page.waitForEvent('popup')
  await page.getByRole('link', { name: 'Miniatura da comparação' }).click()
  const imagePreview = await imageOpened
  const fullSize = imagePreview.getByRole('img', { name: image })
  await expect.poll(() => fullSize.evaluate((node: HTMLImageElement) => node.naturalWidth)).toBe(1)

  const opened = page.waitForEvent('popup')
  await page.getByRole('link', { name: label }).click()
  const preview = await opened
  const frame = preview.locator('iframe')
  await expect(frame).toHaveAttribute('sandbox', 'allow-popups allow-popups-to-escape-sandbox')
  await expect(frame.contentFrame().getByRole('heading', { name: 'Veja as três opções' })).toBeVisible()
  const fallback = frame.contentFrame().locator('noscript details')
  await fallback.locator('summary').click()
  await expect(fallback.locator('p')).toHaveText('Nove conversas visíveis.')
  await expect(fallback.locator('p')).toBeVisible()
  await expect(preview.getByRole('link', { name: 'Baixar arquivo' })).toHaveAttribute('download', name)
})

test('a prévia HTML mostra as imagens e os estilos da pasta e abre os links em outra aba', async ({ page, context }) => {
  const folder = '/projetos/loja/.runtime/redesenho'
  const files: Record<string, string | Buffer> = {
    [`${folder}/index.html`]: `<!doctype html><link rel="stylesheet" href="css/pagina.css">
      <nav><a href="#fim">Ir para o fim</a></nav><h1>Telas novas</h1>
      <a href="depois/m%C3%AAs.png" target="_blank"><img loading="lazy" src="depois/m%C3%AAs.png" alt="Mês" width="60" height="60"></a>
      <a href="outra.html#topo">Outra página</a>
      <div style="height: 3000px"></div><h2 id="fim">Fim da página</h2>`,
    [`${folder}/outra.html`]: '<!doctype html><h1>Segunda página</h1><img src="../redesenho/depois/mês.png" alt="Mês de novo">',
    [`${folder}/css/pagina.css`]: 'h1 { color: rgb(1, 2, 3); background-image: url("../depois/mês.png") }',
    [`${folder}/depois/mês.png`]: png,
  }
  await context.route('**/api/sessions/*/arquivo?*', (route) => {
    expect(route.request().headers()['x-maestro']).toBe('1')
    const body = files[new URL(route.request().url()).searchParams.get('path') ?? '']
    return body === undefined
      ? route.fulfill({ status: 404, json: { detail: 'Arquivo indisponível nesta máquina.' } })
      : route.fulfill({ contentType: 'application/octet-stream', body })
  })
  const width = (image: import('@playwright/test').Locator) => image.evaluate((node: HTMLImageElement) => node.naturalWidth)
  const session = await openSeededSession(page)
  // A tab of its own: Playwright's clicks inside the scriptless frame log errors the page did not cause.
  const reader = await context.newPage()
  await reader.goto(`/sessions/${session}/arquivo?caminho=${encodeURIComponent(`${folder}/index.html`)}`)
  const frame = reader.locator('iframe').contentFrame()
  const heading = frame.getByRole('heading', { name: 'Telas novas' })
  await expect(heading).toBeVisible()
  await expect.poll(() => width(frame.getByRole('img', { name: 'Mês' }))).toBe(1)
  await expect(heading).toHaveCSS('color', 'rgb(1, 2, 3)')
  await expect(heading).toHaveCSS('background-image', /^url\("data:image\/png/)

  const imageOpened = reader.waitForEvent('popup')
  await frame.getByRole('link', { name: 'Mês' }).click()
  const image = await imageOpened
  await expect.poll(() => width(image.getByRole('img', { name: 'mês.png' }))).toBe(1)

  const pageOpened = reader.waitForEvent('popup')
  await frame.getByRole('link', { name: 'Outra página' }).click()
  const other = (await pageOpened).locator('iframe').contentFrame()
  await expect(other.getByRole('heading', { name: 'Segunda página' })).toBeVisible()
  await expect.poll(() => width(other.getByRole('img', { name: 'Mês de novo' }))).toBe(1)

  await frame.getByRole('link', { name: 'Ir para o fim' }).click()
  await expect(frame.getByRole('heading', { name: 'Fim da página' })).toBeInViewport()
  await expect(heading).toBeAttached()
})
