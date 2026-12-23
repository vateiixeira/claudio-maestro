import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import BotMemoryPanel from '../BotMemoryPanel.vue'
import { useBotRoutinesStore } from '../../../stores/botRoutines'
import { useBotsStore } from '../../../stores/bots'
import { useNoticeStore } from '../../../stores/notice'
import { jsonResponse, makeBot, makeBotChat, routeFetch } from '../../../test/factories'
import type { BotMemory, BotMemoryChange } from '../../../types/api'

enableAutoUnmount(afterEach)

let pinia: Pinia
const bot = makeBot({ id: 'b1', name: 'Ana' })

const fact = (text: string, source: string | null = null) => ({ line: `- ${text}`, text, source })
let memory: BotMemory
let history: BotMemoryChange[]
let calls: string[]
let bodies: Record<string, unknown[]>
let answers: Record<string, () => Response>

function change(id: number, overrides: Partial<BotMemoryChange> = {}): BotMemoryChange {
  const at = Date.now()
  return {
    id, bot_id: 'b1', session_id: null, author: { kind: 'person' }, added: [], removed: [], files: [],
    undone_at: null, created_at: Math.floor(at / 1000), at, ...overrides,
  }
}

function dayAgo(days: number): { at: number; created_at: number } {
  const date = new Date()
  date.setHours(12, 0, 0, 0)
  date.setDate(date.getDate() - days)
  return { at: date.getTime(), created_at: Math.floor(date.getTime() / 1000) }
}

function stubBackend() {
  const record = (key: string, init?: RequestInit) => {
    calls.push(key)
    if (init?.body) (bodies[key] ??= []).push(JSON.parse(String(init.body)))
  }
  vi.stubGlobal('fetch', routeFetch({
    'GET /api/bots/b1/memory': () => { calls.push('GET memory'); return jsonResponse(memory) },
    'GET /api/bots/b1/memory/history': () => { calls.push('GET history'); return jsonResponse(history) },
    'POST /api/bots/b1/memory/facts': (init) => { record('remember', init); return answers.remember?.() ?? jsonResponse(memory) },
    'PATCH /api/bots/b1/memory/facts': (init) => { record('edit', init); return answers.edit?.() ?? jsonResponse(memory) },
    'POST /api/bots/b1/memory/forget': (init) => { record('forget', init); return answers.forget?.() ?? jsonResponse(memory) },
    'POST /api/bots/b1/memory/history/7/undo': (init) => { record('undo', init); return answers.undo?.() ?? jsonResponse(memory) },
    'POST /api/open-in-editor': (init) => { record('open', init); return jsonResponse({}) },
  }))
}

async function mountPanel(openHistory?: boolean) {
  const store = useBotsStore(pinia)
  store.bots = [bot]
  store.loaded = true
  const wrapper = mount(BotMemoryPanel, { props: { botId: 'b1', openHistory }, global: { plugins: [pinia] } })
  await flushPromises()
  return wrapper
}

type Wrapper = Awaited<ReturnType<typeof mountPanel>>

async function openHistory(wrapper: Wrapper) {
  await wrapper.get('[data-test="memory-tab-history"]').trigger('click')
  await flushPromises()
}

beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
  memory = {
    facts: [fact('Gosta de café sem açúcar'), fact('Atende às terças', 'um chat')],
    lines: 4, cap: 200, topics: [{ name: 'clientes.md', path: '/data/bots/ana/memory/clientes.md' }],
    path: '/data/bots/ana/MEMORY.md',
  }
  history = []
  calls = []
  bodies = {}
  answers = {}
  stubBackend()
})

describe('BotMemoryPanel, "O que sabe"', () => {
  it('lists the facts, the origin of those that have one and the line count', async () => {
    const wrapper = await mountPanel()
    const rows = wrapper.findAll('[data-test="memory-fact"]')
    expect(rows.map((row) => row.get('[data-test="memory-fact-text"]').text())).toEqual(['Gosta de café sem açúcar', 'Atende às terças'])
    expect(rows[0].find('[data-test="memory-fact-source"]').exists()).toBe(false)
    expect(rows[1].get('[data-test="memory-fact-source"]').text()).toBe('De um chat')
    expect(wrapper.get('[data-test="memory-lines"]').text()).toBe('4 de 200 linhas')
    expect(wrapper.get('[data-test="memory-tab-facts"]').text()).toBe('O que sabe')
    expect(wrapper.get('[data-test="memory-tab-history"]').text()).toBe('Histórico')
  })

  it('says there is nothing saved when there are no facts', async () => {
    memory = { ...memory, facts: [], lines: 0 }
    const wrapper = await mountPanel()
    expect(wrapper.get('[data-test="memory-empty"]').text()).toBe('Nenhum fato salvo ainda.')
  })

  it('remembers a new fact with Enter and clears the field', async () => {
    const wrapper = await mountPanel()
    answers.remember = () => jsonResponse({ ...memory, facts: [...memory.facts, fact('Prefere Pix')], lines: 5 })
    const input = wrapper.get<HTMLInputElement>('[data-test="memory-add"]')
    expect(input.attributes('placeholder')).toBe('Lembrar algo novo…')
    await input.setValue('Prefere Pix')
    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(bodies.remember).toEqual([{ text: 'Prefere Pix' }])
    expect(input.element.value).toBe('')
    expect(wrapper.findAll('[data-test="memory-fact"]')).toHaveLength(3)
    expect(wrapper.get('[data-test="memory-lines"]').text()).toBe('5 de 200 linhas')
  })

  it('shows Salvar beside the field only when it has words, and it remembers the fact', async () => {
    const wrapper = await mountPanel()
    expect(wrapper.find('[data-test="memory-add-save"]').exists()).toBe(false)
    await wrapper.get('[data-test="memory-add"]').setValue('  ')
    expect(wrapper.find('[data-test="memory-add-save"]').exists()).toBe(false)
    await wrapper.get('[data-test="memory-add"]').setValue('Prefere Pix')
    expect(wrapper.get('[data-test="memory-add-save"]').text()).toBe('Salvar')
    await wrapper.get('[data-test="memory-add-save"]').trigger('click')
    await flushPromises()
    expect(bodies.remember).toEqual([{ text: 'Prefere Pix' }])
  })

  it('edits in a text area: Shift+Enter does not save, and Salvar is off when it is empty', async () => {
    const wrapper = await mountPanel()
    await wrapper.findAll('[data-test="memory-fact-edit"]')[0].trigger('click')
    const field = wrapper.get('[data-test="memory-fact-input"]')
    expect(field.element.tagName).toBe('TEXTAREA')
    await field.setValue('Linha um')
    await field.trigger('keydown', { key: 'Enter', shiftKey: true })
    await flushPromises()
    expect(calls).not.toContain('edit')
    await field.setValue('  ')
    expect(wrapper.get('[data-test="memory-fact-save"]').attributes('disabled')).toBeDefined()
  })

  it('asks for words before sending an empty field', async () => {
    const wrapper = await mountPanel()
    const input = wrapper.get('[data-test="memory-add"]')
    await input.setValue('   ')
    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(calls).not.toContain('remember')
    expect(wrapper.get('[data-test="memory-error"]').text()).toBe('Escreva algumas palavras antes.')
  })

  it('shows the message of a refusal and keeps the text', async () => {
    answers.remember = () => jsonResponse({ detail: { code: 'memory_fact_exists', message: 'Esse fato já está na memória.' } }, 409)
    const wrapper = await mountPanel()
    const input = wrapper.get<HTMLInputElement>('[data-test="memory-add"]')
    await input.setValue('Atende às terças')
    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(wrapper.get('[data-test="memory-error"]').text()).toBe('Esse fato já está na memória.')
    expect(input.element.value).toBe('Atende às terças')
  })

  it('edits a fact in place with the line as the screen read it', async () => {
    const wrapper = await mountPanel()
    answers.edit = () => jsonResponse({ ...memory, facts: [fact('Gosta de café com leite'), memory.facts[1]] })
    await wrapper.findAll('[data-test="memory-fact-edit"]')[0].trigger('click')
    const field = wrapper.get<HTMLInputElement>('[data-test="memory-fact-input"]')
    expect(field.element.value).toBe('Gosta de café sem açúcar')
    await field.setValue('Gosta de café com leite')
    await wrapper.get('[data-test="memory-fact-save"]').trigger('click')
    await flushPromises()
    expect(bodies.edit).toEqual([{ line: '- Gosta de café sem açúcar', text: 'Gosta de café com leite' }])
    expect(wrapper.find('[data-test="memory-fact-input"]').exists()).toBe(false)
    expect(wrapper.findAll('[data-test="memory-fact-text"]')[0].text()).toBe('Gosta de café com leite')
  })

  it('saves an edition with Enter and cancels it with Esc', async () => {
    const wrapper = await mountPanel()
    await wrapper.findAll('[data-test="memory-fact-edit"]')[0].trigger('click')
    await wrapper.get('[data-test="memory-fact-input"]').trigger('keydown', { key: 'Escape' })
    expect(wrapper.find('[data-test="memory-fact-input"]').exists()).toBe(false)
    expect(calls).not.toContain('edit')
    await wrapper.findAll('[data-test="memory-fact-edit"]')[0].trigger('click')
    await wrapper.get('[data-test="memory-fact-input"]').setValue('Outro')
    await wrapper.get('[data-test="memory-fact-input"]').trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(bodies.edit).toEqual([{ line: '- Gosta de café sem açúcar', text: 'Outro' }])
  })

  it('cancels an edition with the button, without sending', async () => {
    const wrapper = await mountPanel()
    await wrapper.findAll('[data-test="memory-fact-edit"]')[1].trigger('click')
    expect(wrapper.get('[data-test="memory-fact-cancel"]').text()).toBe('Cancelar')
    await wrapper.get('[data-test="memory-fact-cancel"]').trigger('click')
    expect(wrapper.find('[data-test="memory-fact-input"]').exists()).toBe(false)
    expect(calls).not.toContain('edit')
  })

  it('forgets a fact', async () => {
    const wrapper = await mountPanel()
    answers.forget = () => jsonResponse({ ...memory, facts: [memory.facts[1]], lines: 3 })
    await wrapper.findAll('[data-test="memory-fact-forget"]')[0].trigger('click')
    await flushPromises()
    expect(bodies.forget).toEqual([{ line: '- Gosta de café sem açúcar' }])
    expect(wrapper.findAll('[data-test="memory-fact"]')).toHaveLength(1)
  })

  it('forgetting offers Desfazer, which undoes that entry of the history and reads the memory again', async () => {
    const wrapper = await mountPanel()
    const notice = useNoticeStore(pinia)
    const whole = memory
    answers.forget = () => jsonResponse({ ...memory, facts: [memory.facts[1]], lines: 3 })
    await wrapper.findAll('[data-test="memory-fact-forget"]')[0].trigger('click')
    await flushPromises()
    expect(notice.message).toBe('Fato esquecido.')
    expect(notice.action?.label).toBe('Desfazer')
    history = [change(7, { removed: ['Gosta de café sem açúcar'] }), change(3, { removed: ['Outro fato'] })]
    memory = whole
    notice.runAction()
    await flushPromises()
    expect(calls).toContain('undo')
    expect(calls).not.toContain('remember')
    expect(wrapper.findAll('[data-test="memory-fact"]')).toHaveLength(2)
  })

  it('without the entry in the history, Desfazer writes the fact again', async () => {
    const wrapper = await mountPanel()
    await wrapper.findAll('[data-test="memory-fact-forget"]')[0].trigger('click')
    await flushPromises()
    history = []
    useNoticeStore(pinia).runAction()
    await flushPromises()
    expect(bodies.remember).toEqual([{ text: 'Gosta de café sem açúcar' }])
  })

  it('a refused forgetting offers nothing to undo', async () => {
    answers.forget = () => jsonResponse({ detail: { code: 'memory_fact_gone', message: 'Esse fato não está mais na memória.' } }, 409)
    const wrapper = await mountPanel()
    await wrapper.findAll('[data-test="memory-fact-forget"]')[0].trigger('click')
    await flushPromises()
    expect(useNoticeStore(pinia).message).toBeNull()
  })

  it('shows the message and reads the list again when the fact is gone', async () => {
    answers.forget = () => jsonResponse({ detail: { code: 'memory_fact_gone', message: 'Esse fato não está mais na memória.' } }, 409)
    const wrapper = await mountPanel()
    memory = { ...memory, facts: [memory.facts[1]], lines: 3 }
    await wrapper.findAll('[data-test="memory-fact-forget"]')[0].trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-test="memory-error"]').text()).toBe('Esse fato não está mais na memória.')
    expect(calls.filter((call) => call === 'GET memory')).toHaveLength(2)
    expect(wrapper.findAll('[data-test="memory-fact"]')).toHaveLength(1)
  })

  it('does the same when an edition finds the fact gone', async () => {
    answers.edit = () => jsonResponse({ detail: { code: 'memory_fact_gone', message: 'Esse fato não está mais na memória.' } }, 409)
    const wrapper = await mountPanel()
    await wrapper.findAll('[data-test="memory-fact-edit"]')[0].trigger('click')
    await wrapper.get('[data-test="memory-fact-input"]').setValue('Outro')
    await wrapper.get('[data-test="memory-fact-save"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-test="memory-error"]').text()).toBe('Esse fato não está mais na memória.')
    expect(calls.filter((call) => call === 'GET memory')).toHaveLength(2)
    expect(wrapper.find('[data-test="memory-fact-input"]').exists()).toBe(false)
  })

  it('opens the topic files and the MEMORY.md in the editor', async () => {
    const wrapper = await mountPanel()
    expect(wrapper.get('[data-test="memory-topics"]').text()).toContain('Arquivos por assunto')
    await wrapper.get('[data-test="memory-topic"]').trigger('click')
    await wrapper.get('[data-test="memory-open-file"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-test="memory-open-file"]').text()).toBe('Abrir como arquivo')
    expect(bodies.open).toEqual([{ path: '/data/bots/ana/memory/clientes.md' }, { path: '/data/bots/ana/MEMORY.md' }])
  })

  it('shows no topic list when there are no topic files', async () => {
    memory = { ...memory, topics: [] }
    const wrapper = await mountPanel()
    expect(wrapper.find('[data-test="memory-topics"]').exists()).toBe(false)
  })
})

describe('BotMemoryPanel, "Histórico"', () => {
  it('reads the history only when the tab opens and groups it by day', async () => {
    history = [
      change(3, { added: ['Prefere Pix'] }),
      change(2, { removed: ['Atende aos sábados'], ...dayAgo(1) }),
      change(1, { added: ['a', 'b', 'c'], ...dayAgo(5) }),
    ]
    const wrapper = await mountPanel()
    expect(calls).not.toContain('GET history')
    await openHistory(wrapper)
    expect(calls).toContain('GET history')
    const days = wrapper.findAll('[data-test="history-day"]')
    expect(days.map((day) => day.get('[data-test="history-day-title"]').text().split(/\s/)[0])).toHaveLength(3)
    expect(days[0].get('[data-test="history-day-title"]').text()).toBe('Hoje')
    expect(days[1].get('[data-test="history-day-title"]').text()).toBe('Ontem')
    expect(days[2].get('[data-test="history-day-title"]').text()).not.toMatch(/Hoje|Ontem/)
    expect(wrapper.findAll('[data-test="history-what"]').map((what) => what.text())).toEqual([
      'Adicionou: Prefere Pix', 'Esqueceu: Atende aos sábados', 'Adicionou 3 linhas',
    ])
  })

  it('groups two changes of the same day under one title', async () => {
    history = [change(2, { added: ['A'] }), change(1, { added: ['B'] })]
    const wrapper = await mountPanel()
    await openHistory(wrapper)
    expect(wrapper.findAll('[data-test="history-day"]')).toHaveLength(1)
    expect(wrapper.findAll('[data-test="history-entry"]')).toHaveLength(2)
  })

  it('says who changed: the person, a chat, a chat without title and the bot that forgot', async () => {
    history = [
      change(4, { added: ['A'], author: { kind: 'person' } }),
      change(3, { added: ['B'], author: { kind: 'chat', sessionId: 's1', title: 'Pedidos' } }),
      change(2, { added: ['C'], author: { kind: 'chat', sessionId: 's2', title: null } }),
      change(1, { removed: ['D'], author: { kind: 'bot', sessionId: 's3' } }),
    ]
    const wrapper = await mountPanel()
    await openHistory(wrapper)
    expect(wrapper.findAll('[data-test="history-author"]').map((author) => author.text())).toEqual([
      'Você, nas configurações', 'Conversa “Pedidos”', 'Uma conversa', 'Esquecer, de Uma conversa',
    ])
  })

  it('says "Arrumação" for a change made by the tidy-up and keeps its Undo', async () => {
    history = [change(2, { removed: ['D'], author: { kind: 'tidy-up' } }), change(1, { added: ['A'], author: { kind: 'person' } })]
    const wrapper = await mountPanel()
    await openHistory(wrapper)
    expect(wrapper.findAll('[data-test="history-author"]').map((author) => author.text())).toEqual([
      'Arrumação, Desfazer devolve todas as mudanças dela no MEMORY.md', 'Você, nas configurações',
    ])
    expect(wrapper.findAll('[data-test="history-entry"]')[0].find('[data-test="history-undo"]').exists()).toBe(true)
  })

  it('names the chat of the bot that forgot when the store already knows its title', async () => {
    history = [change(1, { removed: ['D'], author: { kind: 'bot', sessionId: 's3' } })]
    const wrapper = await mountPanel()
    useBotsStore(pinia).chats = { b1: [makeBotChat({ sessionId: 's3', title: 'Limpeza' })] }
    await openHistory(wrapper)
    expect(wrapper.get('[data-test="history-author"]').text()).toBe('Esquecer, de Conversa “Limpeza”')
  })

  it('names the Home Chat "Conversa principal" whatever title was saved (the kickoff text of the old entries)', async () => {
    const kickoff = 'Maestro: você acabou de ser criado. Comece a configuração inicial.'
    history = [
      change(3, { added: ['A'], author: { kind: 'chat', sessionId: 'home1', title: kickoff } }),
      change(2, { added: ['B'], author: { kind: 'chat', sessionId: 'outro', title: 'Home Chat', home: true } }),
      change(1, { removed: ['D'], author: { kind: 'bot', sessionId: 'home1', title: kickoff } }),
    ]
    const wrapper = await mountPanel()
    useBotsStore(pinia).bots = [makeBot({ id: 'b1', chat_session_id: 'home1' })]
    await openHistory(wrapper)
    expect(wrapper.findAll('[data-test="history-author"]').map((author) => author.text())).toEqual([
      'Conversa principal', 'Conversa principal', 'Esquecer, de Conversa principal',
    ])
  })

  it('describes an edition, a forgetting and mixed changes', async () => {
    history = [
      change(4, { added: ['Novo'], removed: ['Velho'] }),
      change(3, { removed: ['x', 'y'] }),
      change(2, { added: ['p', 'q'], removed: ['r'] }),
    ]
    const wrapper = await mountPanel()
    await openHistory(wrapper)
    expect(wrapper.findAll('[data-test="history-what"]').map((what) => what.text())).toEqual([
      'Editou: Novo', 'Esqueceu 2 linhas', 'Alterou 2 linhas',
    ])
  })

  it('shows the empty text when nothing changed yet', async () => {
    const wrapper = await mountPanel()
    await openHistory(wrapper)
    expect(wrapper.get('[data-test="history-empty"]').text()).toBe('Nenhuma mudança ainda.')
  })

  it('undoes a change, reads the history again and takes the facts from the answer', async () => {
    history = [change(7, { added: ['Prefere Pix'] })]
    const wrapper = await mountPanel()
    await openHistory(wrapper)
    history = [change(7, { added: ['Prefere Pix'], undone_at: 1_790_000_100 })]
    answers.undo = () => jsonResponse({ ...memory, facts: [memory.facts[1]], lines: 3 })
    expect(wrapper.get('[data-test="history-undo"]').text()).toBe('Desfazer')
    await wrapper.get('[data-test="history-undo"]').trigger('click')
    await flushPromises()
    expect(calls).toContain('undo')
    expect(calls.filter((call) => call === 'GET history')).toHaveLength(2)
    expect(wrapper.find('[data-test="history-undo"]').exists()).toBe(false)
    await wrapper.get('[data-test="memory-tab-facts"]').trigger('click')
    expect(wrapper.findAll('[data-test="memory-fact"]')).toHaveLength(1)
    expect(wrapper.get('[data-test="memory-lines"]').text()).toBe('3 de 200 linhas')
  })

  it('says there is nothing to undo when the lines changed since', async () => {
    history = [change(7, { added: ['Prefere Pix'] })]
    answers.undo = () => jsonResponse({ detail: { code: 'bot_memory_undo_stale', message: 'Nada a desfazer: essas linhas mudaram desde então.' } }, 409)
    const wrapper = await mountPanel()
    await openHistory(wrapper)
    await wrapper.get('[data-test="history-undo"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-test="history-error"]').text()).toBe('Nada para desfazer: essas linhas mudaram depois.')
    expect(wrapper.find('[data-test="history-undo"]').exists()).toBe(true)
  })

  it('shows the message of the backend for any other refusal of the undo', async () => {
    history = [change(7, { added: ['Prefere Pix'] })]
    answers.undo = () => jsonResponse({ detail: { code: 'bot_not_found', message: 'Bot não encontrado.' } }, 404)
    const wrapper = await mountPanel()
    await openHistory(wrapper)
    await wrapper.get('[data-test="history-undo"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-test="history-error"]').text()).toBe('Bot não encontrado.')
  })

  it('offers no undo for a change already undone', async () => {
    history = [change(7, { added: ['Prefere Pix'], undone_at: 1_790_000_100 })]
    const wrapper = await mountPanel()
    await openHistory(wrapper)
    expect(wrapper.find('[data-test="history-undo"]').exists()).toBe(false)
  })

  it('abre já no Histórico quando pedem (openHistory), lendo o Histórico', async () => {
    history = [change(3, { added: ['Prefere Pix'] })]
    const wrapper = await mountPanel(true)
    expect(wrapper.get('[data-test="memory-tab-history"]').attributes('aria-selected')).toBe('true')
    expect(wrapper.get('[data-test="memory-tab-facts"]').attributes('aria-selected')).toBe('false')
    expect(calls).toContain('GET history')
    expect(wrapper.findAll('[data-test="history-what"]').map((what) => what.text())).toEqual(['Adicionou: Prefere Pix'])
  })

  it('sem openHistory abre nos fatos', async () => {
    const wrapper = await mountPanel()
    expect(wrapper.get('[data-test="memory-tab-facts"]').attributes('aria-selected')).toBe('true')
  })

  it('quando openHistory passa a valer com o painel já aberto, vai para o Histórico', async () => {
    const wrapper = await mountPanel(false)
    await wrapper.setProps({ openHistory: true })
    await flushPromises()
    expect(wrapper.get('[data-test="memory-tab-history"]').attributes('aria-selected')).toBe('true')
  })

  it('comes back to the facts with the first tab', async () => {
    const wrapper = await mountPanel()
    await openHistory(wrapper)
    expect(wrapper.find('[data-test="memory-add"]').exists()).toBe(false)
    await wrapper.get('[data-test="memory-tab-facts"]').trigger('click')
    expect(wrapper.find('[data-test="memory-add"]').exists()).toBe(true)
  })
})

describe('BotMemoryPanel, memória mudada de fora (Desfazer arrumação)', () => {
  it('lê os fatos de novo quando a versão da memória do bot sobe', async () => {
    const wrapper = await mountPanel()
    expect(wrapper.text()).toContain('Gosta de café sem açúcar')
    memory = { ...memory, facts: [fact('Só este fato agora')], lines: 1 }
    const reads = calls.filter((call) => call === 'GET memory').length
    useBotRoutinesStore(pinia).memoryVersion = { b1: 1 }
    await flushPromises()
    expect(calls.filter((call) => call === 'GET memory')).toHaveLength(reads + 1)
    expect(wrapper.text()).toContain('Só este fato agora')
    expect(wrapper.text()).not.toContain('Gosta de café sem açúcar')
  })

  it('lê o Histórico de novo quando ele já estava aberto', async () => {
    history = [change(3, { added: ['Prefere Pix'] })]
    const wrapper = await mountPanel()
    await openHistory(wrapper)
    history = [change(4, { removed: ['Prefere Pix'] }), ...history]
    useBotRoutinesStore(pinia).memoryVersion = { b1: 1 }
    await flushPromises()
    expect(wrapper.findAll('[data-test="history-what"]').map((what) => what.text())).toEqual(['Esqueceu: Prefere Pix', 'Adicionou: Prefere Pix'])
  })

  it('a versão de outro bot não faz nada', async () => {
    await mountPanel()
    const reads = calls.filter((call) => call === 'GET memory').length
    useBotRoutinesStore(pinia).memoryVersion = { outro: 3 }
    await flushPromises()
    expect(calls.filter((call) => call === 'GET memory')).toHaveLength(reads)
  })

  it('não lê o Histórico se ninguém o abriu', async () => {
    await mountPanel()
    useBotRoutinesStore(pinia).memoryVersion = { b1: 1 }
    await flushPromises()
    expect(calls).not.toContain('GET history')
  })
})
