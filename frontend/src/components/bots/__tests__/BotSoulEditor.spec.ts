import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import BotSoulEditor from '../BotSoulEditor.vue'
import { useBotsStore } from '../../../stores/bots'
import { confirmLeave } from '../../../bots/leaveGuard'
import { jsonResponse, makeBot, routeFetch } from '../../../test/factories'

enableAutoUnmount(afterEach)

let pinia: Pinia
const bot = makeBot({ id: 'b1', name: 'Ana', home: '/data/bots/ana-1a2b' })

interface Put { text: string; base_version: string }
let puts: Put[] = []
let opened: string[] = []
let putAnswer: (body: Put) => Response | Promise<Response>

const conflict = (text: string, version: string) =>
  jsonResponse({ detail: { code: 'soul_conflict', message: 'O arquivo mudou no disco.', disk: { text, version } } }, 409)

function stubBackend() {
  vi.stubGlobal('fetch', routeFetch({
    'GET /api/bots/b1/soul': () => jsonResponse({ text: '# Ana\n\nSou a Ana.', version: 'v1' }),
    'PUT /api/bots/b1/soul': async (init) => {
      const body = JSON.parse(String(init?.body)) as Put
      puts.push(body)
      return putAnswer(body)
    },
    'POST /api/open-in-editor': (init) => { opened.push(JSON.parse(String(init?.body)).path); return jsonResponse({}) },
  }))
}

async function mountEditor() {
  const store = useBotsStore(pinia)
  store.bots = [bot]
  store.loaded = true
  const wrapper = mount(BotSoulEditor, { props: { botId: 'b1' }, global: { plugins: [pinia] } })
  await flushPromises()
  return wrapper
}

async function edit(wrapper: Awaited<ReturnType<typeof mountEditor>>, text: string) {
  await wrapper.get('[data-test="soul-mode-edit"]').trigger('click')
  const area = wrapper.get<HTMLTextAreaElement>('[data-test="soul-textarea"]')
  await area.setValue(text)
  return area
}

beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
  puts = []
  opened = []
  putAnswer = (body) => jsonResponse({ text: body.text, version: `v-${body.text.length}` })
  stubBackend()
})

describe('BotSoulEditor', () => {
  it('reads the soul as markdown and counts lines and words', async () => {
    const wrapper = await mountEditor()
    expect(wrapper.get('[data-test="soul-read"] h1').text()).toBe('Ana')
    expect(wrapper.find('[data-test="soul-textarea"]').exists()).toBe(false)
    expect(wrapper.get('[data-test="soul-stats"]').text()).toBe('Linhas: 3, Palavras: 5')
    expect(wrapper.get('[data-test="soul-status"]').text()).toBe('Salvo')
  })

  it('switches to the whole text with "Editar tudo" and back with "Ler"', async () => {
    const wrapper = await mountEditor()
    await wrapper.get('[data-test="soul-mode-edit"]').trigger('click')
    expect(wrapper.get<HTMLTextAreaElement>('[data-test="soul-textarea"]').element.value).toBe('# Ana\n\nSou a Ana.')
    await wrapper.get('[data-test="soul-mode-read"]').trigger('click')
    expect(wrapper.find('[data-test="soul-textarea"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="soul-read"]').exists()).toBe(true)
  })

  it('enters the edition with a double click on the reading', async () => {
    const wrapper = await mountEditor()
    expect(wrapper.get('[data-test="soul-read"]').attributes('title')).toBe('Clique duas vezes para editar')
    await wrapper.get('[data-test="soul-read"]').trigger('dblclick')
    expect(wrapper.find('[data-test="soul-textarea"]').exists()).toBe(true)
  })

  it('opens an empty soul in edition and says the empty text in the reading', async () => {
    vi.stubGlobal('fetch', routeFetch({ 'GET /api/bots/b1/soul': () => jsonResponse({ text: '', version: 'v0' }) }))
    const wrapper = await mountEditor()
    expect(wrapper.find('[data-test="soul-textarea"]').exists()).toBe(true)
    await wrapper.get('[data-test="soul-mode-read"]').trigger('click')
    expect(wrapper.get('[data-test="soul-empty"]').text()).toBe('Ainda sem instruções. Escolha Editar tudo para escrever quem é este bot.')
  })

  it('opens a soul with text in reading', async () => {
    const wrapper = await mountEditor()
    expect(wrapper.find('[data-test="soul-textarea"]').exists()).toBe(false)
  })

  it('saves when the field loses focus, with the version it read', async () => {
    const wrapper = await mountEditor()
    const area = await edit(wrapper, 'Novo texto')
    expect(wrapper.get('[data-test="soul-status"]').text()).toBe('Não salvo')
    await area.trigger('blur')
    await flushPromises()
    expect(puts).toEqual([{ text: 'Novo texto', base_version: 'v1' }])
    expect(wrapper.get('[data-test="soul-status"]').text()).toBe('Salvo')
  })

  it('uses the version of the last save in the next one', async () => {
    const wrapper = await mountEditor()
    const area = await edit(wrapper, 'Um')
    await area.trigger('blur')
    await flushPromises()
    await area.setValue('Dois')
    await area.trigger('blur')
    await flushPromises()
    expect(puts.map((put) => put.base_version)).toEqual(['v1', 'v-2'])
  })

  it('does not save when nothing changed', async () => {
    const wrapper = await mountEditor()
    await wrapper.get('[data-test="soul-mode-edit"]').trigger('click')
    await wrapper.get('[data-test="soul-textarea"]').trigger('blur')
    await flushPromises()
    expect(puts).toEqual([])
  })

  it('shows Salvando… while the save is on its way', async () => {
    let release: (response: Response) => void = () => {}
    putAnswer = () => new Promise<Response>((resolve) => { release = resolve })
    const wrapper = await mountEditor()
    const area = await edit(wrapper, 'Texto')
    await area.trigger('blur')
    await flushPromises()
    expect(wrapper.get('[data-test="soul-status"]').text()).toBe('Salvando…')
    release(jsonResponse({ text: 'Texto', version: 'v2' }))
    await flushPromises()
    expect(wrapper.get('[data-test="soul-status"]').text()).toBe('Salvo')
  })

  it('saves what is unsaved when the component closes', async () => {
    const wrapper = await mountEditor()
    await edit(wrapper, 'Saindo')
    wrapper.unmount()
    await flushPromises()
    expect(puts).toEqual([{ text: 'Saindo', base_version: 'v1' }])
  })

  it('shows the error of a failed save and keeps the text unsaved', async () => {
    putAnswer = () => jsonResponse({ detail: { code: 'invalid_argument', message: 'Arquivo inseguro.' } }, 400)
    const wrapper = await mountEditor()
    const area = await edit(wrapper, 'Texto')
    await area.trigger('blur')
    await flushPromises()
    expect(wrapper.get('[data-test="soul-error"]').text()).toBe('Arquivo inseguro.')
    expect(wrapper.get('[data-test="soul-status"]').text()).toBe('Não salvo')
    expect(area.element.value).toBe('Texto')
  })

  describe('by parts', () => {
    const LONG = '# Ana\n\nSou a Ana.\n\n## Tom\n\nFalo pouco.\n\n## Limites\n\nNão mando e-mail.\n'

    async function mountLong() {
      const base = globalThis.fetch as unknown as (url: string, init?: RequestInit) => Promise<Response>
      vi.stubGlobal('fetch', async (url: string, init?: RequestInit) => (
        url === '/api/bots/b1/soul' && (init?.method ?? 'GET') === 'GET' ? jsonResponse({ text: LONG, version: 'v1' }) : base(url, init)
      ))
      const store = useBotsStore(pinia)
      store.bots = [bot]
      store.loaded = true
      const wrapper = mount(BotSoulEditor, { props: { botId: 'b1' }, global: { plugins: [pinia] }, attachTo: document.body })
      await flushPromises()
      return wrapper
    }

    async function editPart(wrapper: Awaited<ReturnType<typeof mountLong>>, index: number, text: string) {
      await wrapper.findAll('[data-test="part-edit"]')[index]!.trigger('click')
      await wrapper.get('[data-test="part-field"]').setValue(text)
      await wrapper.get('form').trigger('submit')
      await flushPromises()
    }

    it('shows the title and the preview of each part, closed', async () => {
      const wrapper = await mountLong()
      expect(wrapper.findAll('[data-test="part-toggle"]').map((part) => part.text())).toEqual([
        expect.stringContaining('Ana'), expect.stringContaining('Tom'), expect.stringContaining('Limites'),
      ])
      expect(wrapper.find('[data-test="part-body"]').exists()).toBe(false)
    })

    it('saves only the part that changed, from the version it read', async () => {
      const wrapper = await mountLong()
      await editPart(wrapper, 1, '## Tom\n\nFalo muito.')
      expect(puts).toEqual([{ text: LONG.replace('Falo pouco.', 'Falo muito.'), base_version: 'v1' }])
      expect(wrapper.find('[data-test="part-field"]').exists()).toBe(false)
      expect(wrapper.get('[data-test="soul-status"]').text()).toBe('Salvo')
    })

    it('a refusal keeps the part open with what was written, and the rest of the soul as it was', async () => {
      putAnswer = () => jsonResponse({ detail: { code: 'invalid_argument', message: 'Arquivo inseguro.' } }, 400)
      const wrapper = await mountLong()
      await editPart(wrapper, 1, '## Tom\n\nFalo muito.')
      expect(wrapper.get<HTMLTextAreaElement>('[data-test="part-field"]').element.value).toBe('## Tom\n\nFalo muito.')
      expect(wrapper.text()).toContain('Arquivo inseguro.')
      expect(wrapper.find('[data-test="soul-error"]').exists()).toBe(false)
      expect(wrapper.get('[data-test="soul-status"]').text()).toBe('Salvo')
    })

    it('a conflict asks which text wins, with the edit on the screen and nothing else to edit', async () => {
      putAnswer = () => conflict('Texto do disco', 'v9')
      const wrapper = await mountLong()
      await editPart(wrapper, 1, '## Tom\n\nFalo muito.')
      expect(wrapper.find('[data-test="soul-conflict"]').exists()).toBe(true)
      expect(wrapper.find('[data-test="part-edit"]').exists()).toBe(false)
      puts = []
      putAnswer = (body) => jsonResponse({ text: body.text, version: 'v10' })
      await wrapper.get('[data-test="soul-keep-mine"]').trigger('click')
      await flushPromises()
      expect(puts).toEqual([{ text: LONG.replace('Falo pouco.', 'Falo muito.'), base_version: 'v9' }])
    })

    it('leaving with a part changed and not saved asks first; without a change it does not', async () => {
      const wrapper = await mountLong()
      await wrapper.findAll('[data-test="part-edit"]')[1]!.trigger('click')
      expect(await confirmLeave()).toBe(true)
      await wrapper.get('[data-test="part-field"]').setValue('## Tom\n\nOutro tom.')
      const answer = confirmLeave()
      await flushPromises()
      expect(wrapper.text()).toContain('Sair sem salvar o trecho?')
      await wrapper.get('[data-test="confirm-cancel"]').trigger('click')
      expect(await answer).toBe(false)
      expect(wrapper.find('[data-test="part-field"]').exists()).toBe(true)
      const again = confirmLeave()
      await flushPromises()
      await wrapper.get('[data-test="confirm-ok"]').trigger('click')
      expect(await again).toBe(true)
      expect(puts).toEqual([])
    })

    it('a double click inside the field of a part does not open the whole text', async () => {
      const wrapper = await mountLong()
      await wrapper.findAll('[data-test="part-edit"]')[1]!.trigger('click')
      await wrapper.get('[data-test="part-field"]').trigger('dblclick')
      expect(wrapper.find('[data-test="soul-textarea"]').exists()).toBe(false)
    })
  })

  describe('conflict with the disk', () => {
    async function conflicted() {
      putAnswer = () => conflict('Texto do disco', 'v9')
      const wrapper = await mountEditor()
      const area = await edit(wrapper, 'Minha edição')
      await area.trigger('blur')
      await flushPromises()
      return { wrapper, area }
    }

    it('says the file changed and offers both ways out', async () => {
      const { wrapper } = await conflicted()
      expect(wrapper.get('[data-test="soul-conflict"]').text()).toContain('SOUL.md mudou no disco.')
      expect(wrapper.get('[data-test="soul-use-theirs"]').text()).toBe('Usar a do disco')
      expect(wrapper.get('[data-test="soul-keep-mine"]').text()).toBe('Manter a minha')
      expect(wrapper.get('[data-test="soul-status"]').text()).toBe('Não salvo')
    })

    it('adopts the text and the version of the disk with "Usar a do disco"', async () => {
      const { wrapper, area } = await conflicted()
      puts = []
      putAnswer = (body) => jsonResponse({ text: body.text, version: 'v10' })
      await wrapper.get('[data-test="soul-use-theirs"]').trigger('click')
      await flushPromises()
      expect(wrapper.find('[data-test="soul-conflict"]').exists()).toBe(false)
      expect(puts).toEqual([])
      expect(wrapper.get<HTMLTextAreaElement>('[data-test="soul-textarea"]').element.value).toBe('Texto do disco')
      expect(wrapper.get('[data-test="soul-status"]').text()).toBe('Salvo')
      // The next save starts from the version of the disk.
      await area.setValue('Depois')
      await area.trigger('blur')
      await flushPromises()
      expect(puts).toEqual([{ text: 'Depois', base_version: 'v9' }])
    })

    it('saves again over the disk with "Manter a minha", from the version of the disk', async () => {
      const { wrapper } = await conflicted()
      puts = []
      putAnswer = (body) => jsonResponse({ text: body.text, version: 'v10' })
      await wrapper.get('[data-test="soul-keep-mine"]').trigger('click')
      await flushPromises()
      expect(puts).toEqual([{ text: 'Minha edição', base_version: 'v9' }])
      expect(wrapper.find('[data-test="soul-conflict"]').exists()).toBe(false)
      expect(wrapper.get('[data-test="soul-status"]').text()).toBe('Salvo')
    })

    it('shows the conflict again when the disk changed once more', async () => {
      const { wrapper } = await conflicted()
      puts = []
      putAnswer = () => conflict('Terceira versão', 'v11')
      await wrapper.get('[data-test="soul-keep-mine"]').trigger('click')
      await flushPromises()
      expect(puts).toEqual([{ text: 'Minha edição', base_version: 'v9' }])
      expect(wrapper.find('[data-test="soul-conflict"]').exists()).toBe(true)
      // And the next way out is about the newest disk.
      puts = []
      putAnswer = (body) => jsonResponse({ text: body.text, version: 'v12' })
      await wrapper.get('[data-test="soul-keep-mine"]').trigger('click')
      await flushPromises()
      expect(puts).toEqual([{ text: 'Minha edição', base_version: 'v11' }])
      expect(wrapper.find('[data-test="soul-conflict"]').exists()).toBe(false)
    })

    it('does not write over the disk on blur or on close while the conflict is open', async () => {
      const { wrapper, area } = await conflicted()
      puts = []
      await area.trigger('blur')
      wrapper.unmount()
      await flushPromises()
      expect(puts).toEqual([])
    })
  })

  // Leaving the settings (closing the panel, another tab, another route) asks first while the conflict is open: as in the Orca,
  // "Manter a minha" writes the edit over the disk and leaves, "Usar a do disco" takes the disk's text and leaves, and dismissing stays.
  describe('leaving with a conflict open', () => {
    const leaveButton = (name: string) => document.body.querySelector<HTMLElement>(`[data-test="soul-leave-${name}"]`)

    async function conflictedAttached() {
      putAnswer = () => conflict('Texto do disco', 'v9')
      const store = useBotsStore(pinia)
      store.bots = [bot]
      store.loaded = true
      const wrapper = mount(BotSoulEditor, { props: { botId: 'b1' }, global: { plugins: [pinia] }, attachTo: document.body })
      await flushPromises()
      const area = await edit(wrapper, 'Minha edição')
      await area.trigger('blur')
      await flushPromises()
      return wrapper
    }

    it('leaves at once when there is no conflict', async () => {
      const wrapper = await mountEditor()
      await edit(wrapper, 'Só uma edição')
      expect(await confirmLeave()).toBe(true)
      expect(document.body.querySelector('[data-test="soul-leave-dialog"]')).toBeNull()
    })

    it('a save still in flight when the person leaves is waited for: a 409 then shows the conflict instead of losing the edit', async () => {
      let release!: () => void
      putAnswer = () => new Promise<Response>((resolve) => { release = () => resolve(conflict('Texto do disco', 'v9')) })
      const store = useBotsStore(pinia)
      store.bots = [bot]
      store.loaded = true
      const wrapper = mount(BotSoulEditor, { props: { botId: 'b1' }, global: { plugins: [pinia] }, attachTo: document.body })
      await flushPromises()
      const area = await edit(wrapper, 'Minha edição')
      // The blur of the click on "fechar" starts the save; the guard asks right after, with no conflict known yet.
      await area.trigger('blur')
      let decided: boolean | null = null
      const answer = confirmLeave().then((ok) => { decided = ok; return ok })
      await flushPromises()
      expect(decided).toBeNull()
      release()
      await flushPromises()
      expect(decided).toBeNull()
      expect(document.body.querySelector('[data-test="soul-leave-dialog"]')).not.toBeNull()
      leaveButton('stay')?.click()
      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', cancelable: true, bubbles: true }))
      expect(await answer).toBe(false)
      expect(wrapper.find('[data-test="soul-conflict"]').exists()).toBe(true)
      wrapper.unmount()
    })

    it('asks with the leave description and the two ways out', async () => {
      const wrapper = await conflictedAttached()
      const answer = confirmLeave()
      await flushPromises()
      const dialog = document.body.querySelector('[data-test="soul-leave-dialog"]')!
      expect(dialog.textContent).toContain('SOUL.md mudou no disco.')
      expect(dialog.textContent).toContain('Mantenha a sua edição ou use o arquivo como está agora antes de sair.')
      expect(leaveButton('theirs')!.textContent).toBe('Usar a do disco')
      expect(leaveButton('mine')!.textContent).toBe('Manter a minha')
      expect(leaveButton('stay')).toBeNull()
      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', cancelable: true, bubbles: true }))
      expect(await answer).toBe(false)
      wrapper.unmount()
    })

    it('"Manter a minha" writes the edit over the disk and leaves', async () => {
      const wrapper = await conflictedAttached()
      puts = []
      putAnswer = (body) => jsonResponse({ text: body.text, version: 'v10' })
      const answer = confirmLeave()
      await flushPromises()
      leaveButton('mine')!.click()
      expect(await answer).toBe(true)
      expect(puts).toEqual([{ text: 'Minha edição', base_version: 'v9' }])
      expect(document.body.querySelector('[data-test="soul-leave-dialog"]')).toBeNull()
      wrapper.unmount()
    })

    it('stays when keeping the edit fails', async () => {
      const wrapper = await conflictedAttached()
      putAnswer = () => jsonResponse({ detail: { code: 'invalid_argument', message: 'Arquivo inseguro.' } }, 400)
      const answer = confirmLeave()
      await flushPromises()
      leaveButton('mine')!.click()
      expect(await answer).toBe(false)
      expect(wrapper.get('[data-test="soul-error"]').text()).toBe('Arquivo inseguro.')
      wrapper.unmount()
    })

    it('"Usar a do disco" takes the disk text without writing and leaves', async () => {
      const wrapper = await conflictedAttached()
      puts = []
      const answer = confirmLeave()
      await flushPromises()
      leaveButton('theirs')!.click()
      expect(await answer).toBe(true)
      expect(puts).toEqual([])
      expect(wrapper.find('[data-test="soul-conflict"]').exists()).toBe(false)
      wrapper.unmount()
    })

    it('Esc dismisses and stays', async () => {
      const wrapper = await conflictedAttached()
      const answer = confirmLeave()
      await flushPromises()
      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', cancelable: true, bubbles: true }))
      expect(await answer).toBe(false)
      expect(wrapper.find('[data-test="soul-conflict"]').exists()).toBe(true)
      wrapper.unmount()
    })

    it('two asks at once show one dialog and share the answer', async () => {
      const wrapper = await conflictedAttached()
      const first = confirmLeave()
      const second = confirmLeave()
      await flushPromises()
      expect(document.body.querySelectorAll('[data-test="soul-leave-dialog"]')).toHaveLength(1)
      leaveButton('theirs')!.click()
      expect(await Promise.all([first, second])).toEqual([true, true])
      wrapper.unmount()
    })

    it('stops asking once the editor is gone', async () => {
      const wrapper = await conflictedAttached()
      wrapper.unmount()
      expect(await confirmLeave()).toBe(true)
    })
  })

  it('opens SOUL.md of the folder of the bot in the editor', async () => {
    const wrapper = await mountEditor()
    await wrapper.get('[data-test="soul-open-file"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-test="soul-open-file"]').text()).toBe('Abrir como arquivo')
    expect(opened).toEqual(['/data/bots/ana-1a2b/SOUL.md'])
  })

  it('shows the message when the soul cannot be read', async () => {
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/bots/b1/soul': () => jsonResponse({ detail: { code: 'invalid_argument', message: 'SOUL.md não é um arquivo seguro.' } }, 400),
    }))
    const wrapper = await mountEditor()
    expect(wrapper.get('[data-test="soul-error"]').text()).toBe('SOUL.md não é um arquivo seguro.')
    expect(wrapper.find('[data-test="soul-textarea"]').exists()).toBe(false)
  })
})
