import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { enableAutoUnmount, mount, type VueWrapper } from '@vue/test-utils'
import BotItemQuestion from '../BotItemQuestion.vue'
import { resetHeld } from '../../../../bots/itemAsk'
import { makeBotItem } from '../../../../test/factories'
import type { BotItem, BotItemDecision, BotItemQuestionView } from '../../../../types/api'

enableAutoUnmount(afterEach)
beforeEach(resetHeld)

const plain: BotItemQuestionView = { eventId: 'e7', text: 'Posso **apagar** a pasta `tmp`?', gist: 'Apagar tmp?' }

const bank: BotItemDecision = { prompt: 'Qual banco?', options: [{ label: 'SQLite' }, { label: 'Postgres', detail: 'mais pesado' }, { label: 'MySQL' }], recommended: 1 }
const envs: BotItemDecision = { prompt: 'Quais ambientes?', options: [{ label: 'dev' }, { label: 'prod' }], multi: true }
const erase: BotItemDecision = { prompt: 'Posso apagar `tmp`?', options: [{ label: 'Sim' }, { label: 'Não' }] }

// The text of an ask is the bot's context, then each decision with its options (`items_store.ask_text`).
function askText(decisions: BotItemDecision[], context: string): string {
  const blocks = decisions.map((decision, index) => {
    const head = decisions.length > 1 ? `${index + 1}. ${decision.prompt}` : decision.prompt
    return [head, ...decision.options.map((option) => `   - ${option.label}`)].join('\n')
  })
  return [context, ...blocks].filter(Boolean).join('\n\n')
}

function asked(decisions: BotItemDecision[], open?: number[], eventId = 'e7', context = 'Contexto do bot.'): BotItem {
  const text = askText(decisions, context)
  return makeBotItem({
    status: 'needs_you',
    question: { eventId, text, gist: 'g', decisions, ...(open ? { open } : {}) },
  })
}

type Answer = { text: string; answers: string; skipped: string[] }
type Exposed = { handleKey: (event: KeyboardEvent) => boolean }

function mountQuestion(item: BotItem, disabled = false) {
  return mount(BotItemQuestion, { props: { item, botName: 'Ana', disabled }, attachTo: document.body })
}
const answers = (wrapper: VueWrapper): Answer[] => (wrapper.emitted('answer') ?? []).map((args) => args[0] as Answer)
const options = (wrapper: VueWrapper) => wrapper.findAll('[data-test="ask-option"]')
const labels = (wrapper: VueWrapper) => options(wrapper).map((row) => row.find('[data-test="ask-option-label"]').text())
const press = (wrapper: VueWrapper, key: string, init: KeyboardEventInit = {}, target?: EventTarget) => {
  const event = new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true, ...init })
  if (target) Object.defineProperty(event, 'target', { value: target })
  return { handled: (wrapper.vm as unknown as Exposed).handleKey(event), event }
}

describe('BotItemQuestion sem respostas rápidas', () => {
  it('mostra o texto da pergunta em markdown', () => {
    const wrapper = mountQuestion(makeBotItem({ status: 'needs_you', question: plain }))
    expect(wrapper.html()).toContain('<strong>apagar</strong>')
    expect(wrapper.html()).toContain('<code>tmp</code>')
  })

  it('não executa HTML que vem do bot', () => {
    const wrapper = mountQuestion(makeBotItem({ question: { ...plain, text: '<img src=x onerror=alert(1)>' } }))
    expect(wrapper.find('img').exists()).toBe(false)
  })

  it('sem pergunta não mostra nada', () => {
    const wrapper = mountQuestion(makeBotItem({ question: null }))
    expect(wrapper.text()).toBe('')
  })

  it('a linha "Sua resposta…" leva à caixa de comentário', async () => {
    const wrapper = mountQuestion(makeBotItem({ question: plain }))
    const row = wrapper.get('[data-test="ask-your-answer"]')
    expect(row.text()).toContain('Sua resposta…')
    await row.trigger('click')
    expect(wrapper.emitted('toBox')).toHaveLength(1)
    expect(answers(wrapper)).toEqual([])
  })

  it('a tecla 1 faz o mesmo e as outras não são tratadas', () => {
    const wrapper = mountQuestion(makeBotItem({ question: plain }))
    expect(press(wrapper, '2').handled).toBe(false)
    expect(press(wrapper, '1').handled).toBe(true)
    expect(wrapper.emitted('toBox')).toHaveLength(1)
  })
})

describe('BotItemQuestion com uma decisão', () => {
  it('mostra a recomendada primeiro, com a marca e a estrela, e o contexto do bot', () => {
    const wrapper = mountQuestion(asked([bank]))
    expect(labels(wrapper)).toEqual(['Postgres', 'SQLite', 'MySQL'])
    const first = options(wrapper)[0]!
    expect(first.text()).toContain('Recomendada')
    expect(first.find('[role="img"]').attributes('aria-label')).toBe('Sugerida')
    expect(options(wrapper)[1]!.text()).not.toContain('Recomendada')
    expect(wrapper.text()).toContain('Contexto do bot.')
    expect(wrapper.text()).toContain('Qual banco?')
  })

  it('numera as linhas com as teclas e a de "Outra…" é a seguinte', () => {
    const wrapper = mountQuestion(asked([bank]))
    expect(options(wrapper).map((row) => row.find('kbd').text())).toEqual(['1', '2', '3'])
    expect(wrapper.get('[data-test="ask-other-row"]').find('kbd').text()).toBe('4')
  })

  it('um clique numa resposta envia o rótulo, a pergunta que responde e nenhuma pulada', async () => {
    const wrapper = mountQuestion(asked([bank]))
    await options(wrapper)[1]!.trigger('click')
    expect(answers(wrapper)).toEqual([{ text: 'SQLite', answers: 'e7', skipped: [] }])
  })

  it('desligada, as respostas não enviam', async () => {
    const wrapper = mountQuestion(asked([bank]), true)
    expect(options(wrapper)[0]!.attributes('disabled')).toBeDefined()
    await options(wrapper)[0]!.trigger('click')
    expect(answers(wrapper)).toEqual([])
  })

  it('só as decisões abertas aparecem', () => {
    const wrapper = mountQuestion(asked([bank, envs, erase], [2]))
    expect(wrapper.text()).toContain('Posso apagar tmp?')
    expect(wrapper.text()).not.toContain('Qual banco?')
    expect(wrapper.text()).not.toContain('Quais ambientes?')
    expect(labels(wrapper)).toEqual(['Sim', 'Não'])
  })

  it('uma decisão aberta entre várias manda a linha "pergunta → resposta"', async () => {
    const wrapper = mountQuestion(asked([bank, erase], [1]))
    await options(wrapper)[1]!.trigger('click')
    expect(answers(wrapper)).toEqual([{ text: 'Posso apagar tmp? → Não', answers: 'e7', skipped: [] }])
  })
})

describe('BotItemQuestion teclas', () => {
  it('1 a n escolhem a linha, na ordem em que aparece', () => {
    const wrapper = mountQuestion(asked([bank]))
    const { handled, event } = press(wrapper, '3')
    expect(handled).toBe(true)
    expect(event.defaultPrevented).toBe(true)
    expect(answers(wrapper)).toEqual([{ text: 'MySQL', answers: 'e7', skipped: [] }])
  })

  it('n+1 abre o campo da outra resposta e põe o foco nele', async () => {
    const wrapper = mountQuestion(asked([bank]))
    expect(wrapper.find('[data-test="ask-other-input"]').exists()).toBe(false)
    expect(press(wrapper, '4').handled).toBe(true)
    await wrapper.vm.$nextTick()
    await wrapper.vm.$nextTick()
    const input = wrapper.get('[data-test="ask-other-input"]')
    expect(document.activeElement).toBe(input.element)
  })

  it('além de n+1 não trata a tecla', () => {
    const wrapper = mountQuestion(asked([bank]))
    expect(press(wrapper, '5').handled).toBe(false)
    expect(press(wrapper, '9').handled).toBe(false)
    expect(answers(wrapper)).toEqual([])
  })

  it('não trata com modificador, outra tecla, repetição, desligada ou dentro de um campo', () => {
    const wrapper = mountQuestion(asked([bank]))
    expect(press(wrapper, '1', { ctrlKey: true }).handled).toBe(false)
    expect(press(wrapper, '1', { metaKey: true }).handled).toBe(false)
    expect(press(wrapper, '1', { altKey: true }).handled).toBe(false)
    expect(press(wrapper, '1', { shiftKey: true }).handled).toBe(false)
    expect(press(wrapper, '1', { repeat: true }).handled).toBe(false)
    expect(press(wrapper, 'a').handled).toBe(false)
    expect(press(wrapper, '0').handled).toBe(false)
    const field = document.createElement('input')
    expect(press(wrapper, '1', {}, field).handled).toBe(false)
    const area = document.createElement('textarea')
    expect(press(wrapper, '1', {}, area).handled).toBe(false)
    expect(answers(wrapper)).toEqual([])
  })

  it('desligada não trata a tecla', () => {
    const wrapper = mountQuestion(asked([bank]), true)
    expect(press(wrapper, '1').handled).toBe(false)
  })

  it('numa decisão multi a tecla marca e desmarca a linha', async () => {
    const wrapper = mountQuestion(asked([envs]))
    press(wrapper, '2')
    await wrapper.vm.$nextTick()
    expect(options(wrapper)[1]!.attributes('aria-checked')).toBe('true')
    press(wrapper, '2')
    await wrapper.vm.$nextTick()
    expect(options(wrapper)[1]!.attributes('aria-checked')).toBe('false')
    expect(answers(wrapper)).toEqual([])
  })
})

describe('BotItemQuestion "Outra…"', () => {
  async function openOther(wrapper: VueWrapper) {
    await wrapper.get('[data-test="ask-other-row"]').trigger('click')
    return wrapper.get('[data-test="ask-other-input"]')
  }

  it('abre o campo com os textos da tela', async () => {
    const wrapper = mountQuestion(asked([bank]))
    const input = await openOther(wrapper)
    expect(input.attributes('placeholder')).toBe('Sua resposta…')
    expect(input.attributes('aria-label')).toBe('Outra resposta')
    expect(wrapper.text()).toContain('Shift+Enter leva a resposta para a caixa de comentário, onde dá para anexar arquivos')
    expect(wrapper.get('[data-test="ask-send-other"]').text()).toBe('Enviar resposta')
  })

  it('Enter envia o que foi escrito, sem as pontas', async () => {
    const wrapper = mountQuestion(asked([bank]))
    const input = await openOther(wrapper)
    await input.setValue('  Depende do prazo  ')
    await input.trigger('keydown', { key: 'Enter' })
    expect(answers(wrapper)).toEqual([{ text: 'Depende do prazo', answers: 'e7', skipped: [] }])
  })

  it('o botão envia e fica desligado com o campo vazio', async () => {
    const wrapper = mountQuestion(asked([bank]))
    const input = await openOther(wrapper)
    expect(wrapper.get('[data-test="ask-send-other"]').attributes('disabled')).toBeDefined()
    await input.setValue('Outra coisa')
    await wrapper.get('[data-test="ask-send-other"]').trigger('click')
    expect(answers(wrapper)).toEqual([{ text: 'Outra coisa', answers: 'e7', skipped: [] }])
  })

  it('Enter no campo vazio escolhe a recomendada', async () => {
    const wrapper = mountQuestion(asked([bank]))
    const input = await openOther(wrapper)
    await input.trigger('keydown', { key: 'Enter' })
    expect(answers(wrapper)).toEqual([{ text: 'Postgres', answers: 'e7', skipped: [] }])
  })

  it('Enter no campo vazio sem recomendada não envia nada', async () => {
    const wrapper = mountQuestion(asked([erase]))
    const input = await openOther(wrapper)
    await input.trigger('keydown', { key: 'Enter' })
    expect(answers(wrapper)).toEqual([])
  })

  it('Shift+Enter e Alt+Enter respondem na caixa de comentário', async () => {
    const wrapper = mountQuestion(asked([bank]))
    const input = await openOther(wrapper)
    await input.setValue('com anexo')
    await input.trigger('keydown', { key: 'Enter', shiftKey: true })
    await input.trigger('keydown', { key: 'Enter', altKey: true })
    expect(wrapper.emitted('toBox')).toHaveLength(2)
    expect(answers(wrapper)).toEqual([])
  })

  it('ignora o Enter que confirma uma composição', async () => {
    const wrapper = mountQuestion(asked([bank]))
    const input = await openOther(wrapper)
    await input.setValue('ação')
    await input.trigger('keydown', { key: 'Enter', isComposing: true })
    expect(answers(wrapper)).toEqual([])
  })
})

describe('BotItemQuestion com várias marcações', () => {
  it('marca as linhas e envia os rótulos juntos pelo botão Enviar', async () => {
    const wrapper = mountQuestion(asked([envs]))
    expect(wrapper.get('[data-test="ask-multi-action"]').text()).toBe('Enviar')
    expect(wrapper.get('[data-test="ask-multi-action"]').attributes('disabled')).toBeDefined()
    await options(wrapper)[0]!.trigger('click')
    await options(wrapper)[1]!.trigger('click')
    expect(options(wrapper).every((row) => row.attributes('aria-checked') === 'true')).toBe(true)
    await wrapper.get('[data-test="ask-multi-action"]').trigger('click')
    expect(answers(wrapper)).toEqual([{ text: 'dev, prod', answers: 'e7', skipped: [] }])
  })

  it('junta as palavras de "Outra…" às marcadas', async () => {
    const wrapper = mountQuestion(asked([envs]))
    await options(wrapper)[1]!.trigger('click')
    await wrapper.get('[data-test="ask-other-row"]').trigger('click')
    await wrapper.get('[data-test="ask-other-input"]').setValue('staging')
    await wrapper.get('[data-test="ask-other-input"]').trigger('keydown', { key: 'Enter' })
    expect(answers(wrapper)).toEqual([{ text: 'prod, staging', answers: 'e7', skipped: [] }])
  })

  it('entre as decisões o botão é "Próxima" e não envia', async () => {
    const wrapper = mountQuestion(asked([envs, erase]))
    expect(wrapper.get('[data-test="ask-multi-action"]').text()).toBe('Próxima')
    await options(wrapper)[0]!.trigger('click')
    await wrapper.get('[data-test="ask-multi-action"]').trigger('click')
    expect(answers(wrapper)).toEqual([])
    expect(wrapper.text()).toContain('Posso apagar tmp?')
    await options(wrapper)[0]!.trigger('click')
    expect(answers(wrapper)).toEqual([{ text: 'Quais ambientes? → dev\nPosso apagar tmp? → Sim', answers: 'e7', skipped: [] }])
  })
})

describe('BotItemQuestion em passos', () => {
  it('mostra a primeira decisão e a contagem, e dobra a respondida', async () => {
    const wrapper = mountQuestion(asked([bank, envs, erase]))
    expect(wrapper.get('[data-test="ask-count"]').text()).toBe('0 de 3 respondidas')
    expect(wrapper.text()).toContain('Qual banco?')
    expect(wrapper.text()).not.toContain('Quais ambientes?')
    await options(wrapper)[0]!.trigger('click')
    expect(answers(wrapper)).toEqual([])
    expect(wrapper.get('[data-test="ask-count"]').text()).toBe('1 de 3 respondidas')
    const folded = wrapper.get('[data-test="ask-folded"]')
    expect(folded.text()).toContain('Qual banco?')
    expect(folded.text()).toContain('Postgres')
    expect(folded.text()).toContain('Respondida')
    expect(wrapper.text()).toContain('Quais ambientes?')
  })

  it('a contagem inclui as decisões respondidas antes', () => {
    const wrapper = mountQuestion(asked([bank, envs, erase], [1, 2]))
    expect(wrapper.get('[data-test="ask-count"]').text()).toBe('1 de 3 respondidas')
  })

  it('a última resposta envia tudo num só comentário', async () => {
    const wrapper = mountQuestion(asked([bank, envs, erase]))
    await options(wrapper)[0]!.trigger('click')
    await options(wrapper)[0]!.trigger('click')
    await wrapper.get('[data-test="ask-multi-action"]').trigger('click')
    expect(answers(wrapper)).toEqual([])
    await options(wrapper)[1]!.trigger('click')
    expect(answers(wrapper)).toEqual([
      { text: 'Qual banco? → Postgres\nQuais ambientes? → dev\nPosso apagar tmp? → Não', answers: 'e7', skipped: [] },
    ])
  })

  it('pular dobra a decisão como "Pulada" e a pulada vai em skipped', async () => {
    const wrapper = mountQuestion(asked([bank, erase]))
    await wrapper.get('[data-test="ask-skip"]').trigger('click')
    expect(wrapper.get('[data-test="ask-folded"]').text()).toContain('Pulada')
    expect(answers(wrapper)).toEqual([])
    await options(wrapper)[0]!.trigger('click')
    expect(answers(wrapper)).toEqual([{ text: 'Posso apagar tmp? → Sim', answers: 'e7', skipped: ['Qual banco?'] }])
  })

  it('pular a última com respostas antes envia o que foi respondido', async () => {
    const wrapper = mountQuestion(asked([bank, erase]))
    await options(wrapper)[0]!.trigger('click')
    await wrapper.get('[data-test="ask-skip"]').trigger('click')
    expect(answers(wrapper)).toEqual([{ text: 'Qual banco? → Postgres', answers: 'e7', skipped: ['Posso apagar tmp?'] }])
  })

  it('pular tudo não envia nada', async () => {
    const wrapper = mountQuestion(asked([bank, erase]))
    await wrapper.get('[data-test="ask-skip"]').trigger('click')
    await wrapper.get('[data-test="ask-skip"]').trigger('click')
    expect(answers(wrapper)).toEqual([])
  })

  it('uma decisão só não oferece pular', () => {
    expect(mountQuestion(asked([bank])).find('[data-test="ask-skip"]').exists()).toBe(false)
    expect(mountQuestion(asked([bank, erase], [1])).find('[data-test="ask-skip"]').exists()).toBe(false)
  })

  it('Alterar reabre a decisão e uma nova escolha a dobra de novo', async () => {
    const wrapper = mountQuestion(asked([bank, erase]))
    await options(wrapper)[0]!.trigger('click')
    const change = wrapper.get('[data-test="ask-change"]')
    expect(change.text()).toBe('Alterar')
    expect(change.attributes('aria-label')).toBe('Qual banco?: Postgres. Alterar resposta')
    await change.trigger('click')
    expect(wrapper.text()).toContain('Qual banco?')
    expect(labels(wrapper)).toEqual(['Postgres', 'SQLite', 'MySQL'])
    await options(wrapper)[1]!.trigger('click')
    expect(wrapper.get('[data-test="ask-folded"]').text()).toContain('SQLite')
    await options(wrapper)[0]!.trigger('click')
    expect(answers(wrapper)).toEqual([{ text: 'Qual banco? → SQLite\nPosso apagar tmp? → Sim', answers: 'e7', skipped: [] }])
  })

  it('o botão Enviar do rodapé manda o que já foi respondido e fecha o resto em skipped, como o Orca', async () => {
    const wrapper = mountQuestion(asked([bank, envs, erase]))
    const send = wrapper.get('[data-test="ask-footer-send"]')
    expect(send.attributes('disabled')).toBeDefined()
    await options(wrapper)[0]!.trigger('click')
    expect(send.attributes('disabled')).toBeUndefined()
    await send.trigger('click')
    // Sem isto a pergunta sumiria da tela e continuaria aberta no backend, e o próximo comentário viraria resposta a ela.
    expect(answers(wrapper)).toEqual([{ text: 'Qual banco? → Postgres', answers: 'e7', skipped: ['Quais ambientes?', 'Posso apagar tmp?'] }])
  })

  it('o envio parcial só fecha as decisões ainda abertas, não as já respondidas antes', async () => {
    const wrapper = mountQuestion(asked([bank, envs, erase], [0, 2]))
    await options(wrapper)[0]!.trigger('click')
    await wrapper.get('[data-test="ask-footer-send"]').trigger('click')
    expect(answers(wrapper)).toEqual([{ text: 'Qual banco? → Postgres', answers: 'e7', skipped: ['Posso apagar tmp?'] }])
  })

  it('com algum pulo o envio parcial leva em skipped todas as sem resposta, pulada ou pendente', async () => {
    const wrapper = mountQuestion(asked([bank, envs, erase]))
    await options(wrapper)[0]!.trigger('click')
    await wrapper.get('[data-test="ask-skip"]').trigger('click')
    await wrapper.get('[data-test="ask-footer-send"]').trigger('click')
    expect(answers(wrapper)).toEqual([{ text: 'Qual banco? → Postgres', answers: 'e7', skipped: ['Quais ambientes?', 'Posso apagar tmp?'] }])
  })

  it('mostra "Enviando…" enquanto o envio não termina', async () => {
    const wrapper = mountQuestion(asked([bank, erase]))
    await options(wrapper)[0]!.trigger('click')
    await options(wrapper)[0]!.trigger('click')
    expect(wrapper.get('[data-test="ask-footer-send"]').text()).toBe('Enviar')
    await wrapper.setProps({ disabled: true })
    expect(wrapper.get('[data-test="ask-footer-send"]').text()).toBe('Enviando…')
    expect(wrapper.get('[data-test="ask-footer-send"]').attributes('disabled')).toBeDefined()
    await wrapper.setProps({ disabled: false })
    expect(wrapper.get('[data-test="ask-footer-send"]').text()).toBe('Enviar')
  })

  it('"Enviando…" não aparece quando a tela está desligada por outro motivo', async () => {
    const wrapper = mountQuestion(asked([bank, erase]))
    await wrapper.setProps({ disabled: true })
    expect(wrapper.get('[data-test="ask-footer-send"]').text()).toBe('Enviar')
  })

  it('as teclas valem para a decisão que está à mostra', async () => {
    const wrapper = mountQuestion(asked([bank, erase]))
    press(wrapper, '1')
    await wrapper.vm.$nextTick()
    expect(wrapper.text()).toContain('Posso apagar tmp?')
    press(wrapper, '2')
    expect(answers(wrapper)).toEqual([{ text: 'Qual banco? → Postgres\nPosso apagar tmp? → Não', answers: 'e7', skipped: [] }])
  })
})

describe('BotItemQuestion pergunta substituída (409 item_changed)', () => {
  it('mantém as escolhas, avisa e mostra a pergunta nova sem enviar nada', async () => {
    const wrapper = mountQuestion(asked([bank, erase], undefined, 'e7'))
    await options(wrapper)[0]!.trigger('click')
    expect(wrapper.find('[data-test="ask-replaced"]').exists()).toBe(false)

    await wrapper.setProps({ item: asked([envs, erase], undefined, 'e9', 'Agora outra coisa.') })

    expect(wrapper.get('[data-test="ask-replaced"]').text()).toBe('O bot fez uma pergunta nova. Leia e responda.')
    const old = wrapper.get('[data-test="ask-replaced-old"]')
    expect(old.text()).toContain('Substituída por uma pergunta mais nova')
    expect(old.text()).toContain('Qual banco? → Postgres')
    expect(old.text()).toContain('ainda não enviada')
    expect(wrapper.text()).toContain('Quais ambientes?')
    expect(wrapper.text()).toContain('Agora outra coisa.')
    expect(wrapper.get('[data-test="ask-count"]').text()).toBe('0 de 2 respondidas')
    expect(answers(wrapper)).toEqual([])
  })

  it('responder a pergunta nova envia com o evento novo e sem o que era da antiga', async () => {
    const wrapper = mountQuestion(asked([bank, erase], undefined, 'e7'))
    await options(wrapper)[0]!.trigger('click')
    await wrapper.setProps({ item: asked([erase], undefined, 'e9') })
    await options(wrapper)[0]!.trigger('click')
    expect(answers(wrapper)).toEqual([{ text: 'Sim', answers: 'e9', skipped: [] }])
  })

  it('a pergunta nova sem nenhuma escolha guardada não avisa, igual a montar de novo', async () => {
    const wrapper = mountQuestion(asked([bank], undefined, 'e7'))
    await wrapper.setProps({ item: asked([erase], undefined, 'e9') })
    expect(wrapper.find('[data-test="ask-replaced"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="ask-replaced-old"]').exists()).toBe(false)
    const again = mountQuestion(asked([erase], undefined, 'e9'))
    expect(again.find('[data-test="ask-replaced"]').exists()).toBe(false)
  })

  it('trocar o item da instância tira o aviso e a decisão reaberta do item anterior', async () => {
    const wrapper = mountQuestion(asked([bank, erase], undefined, 'e7'))
    await options(wrapper)[0]!.trigger('click')
    await wrapper.get('[data-test="ask-change"]').trigger('click')
    await wrapper.setProps({ item: asked([bank, erase], undefined, 'e9') })
    expect(wrapper.find('[data-test="ask-replaced"]').exists()).toBe(true)

    const other = { ...asked([envs, erase], undefined, 'e3'), uid: 'it2' }
    await wrapper.setProps({ item: other })
    expect(wrapper.find('[data-test="ask-replaced"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="ask-replaced-old"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="ask-folded"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('Quais ambientes?')
    expect(wrapper.get('[data-test="ask-count"]').text()).toBe('0 de 2 respondidas')
  })

  it('trocar o item não derruba o que estava guardado para o anterior', async () => {
    const wrapper = mountQuestion(asked([bank, erase], undefined, 'e7'))
    await options(wrapper)[0]!.trigger('click')
    await wrapper.setProps({ item: { ...asked([envs, erase], undefined, 'e3'), uid: 'it2' } })
    await wrapper.setProps({ item: asked([bank, erase], undefined, 'e7') })
    expect(wrapper.get('[data-test="ask-folded"]').text()).toContain('Postgres')
  })

  it('as escolhas guardadas sobrevivem a montar o componente de novo', async () => {
    const first = mountQuestion(asked([bank, erase], undefined, 'e7'))
    await options(first)[0]!.trigger('click')
    first.unmount()
    const again = mountQuestion(asked([bank, erase], undefined, 'e7'))
    expect(again.get('[data-test="ask-folded"]').text()).toContain('Postgres')
    expect(again.get('[data-test="ask-count"]').text()).toBe('1 de 2 respondidas')
  })

  it('remontar com a pergunta já trocada avisa quando havia escolhas guardadas', async () => {
    const first = mountQuestion(asked([bank, erase], undefined, 'e7'))
    await options(first)[0]!.trigger('click')
    first.unmount()
    const again = mountQuestion(asked([erase], undefined, 'e9'))
    expect(again.find('[data-test="ask-replaced"]').exists()).toBe(true)
    expect(again.get('[data-test="ask-replaced-old"]').text()).toContain('Qual banco? → Postgres')
  })

  it('uma pergunta que some e volta nova não é uma substituição', async () => {
    const wrapper = mountQuestion(asked([bank], undefined, 'e7'))
    await wrapper.setProps({ item: makeBotItem({ question: null }) })
    await wrapper.setProps({ item: asked([erase], undefined, 'e9') })
    expect(wrapper.find('[data-test="ask-replaced"]').exists()).toBe(false)
  })
})

describe('BotItemQuestion teclas dentro de um diálogo que contém a pergunta (painel da Inbox, gaveta do bot)', () => {
  afterEach(() => {
    document.querySelectorAll('[role="dialog"], [role="menu"]').forEach((node) => node.remove())
  })

  function inDialog(item: BotItem, levels = 1) {
    let host: HTMLElement = document.body
    for (let level = 0; level < levels; level++) {
      const dialog = document.createElement('div')
      dialog.setAttribute('role', 'dialog')
      dialog.setAttribute('aria-modal', 'true')
      host.appendChild(dialog)
      host = dialog
    }
    const mount_ = mount(BotItemQuestion, { props: { item, botName: 'Ana', disabled: false }, attachTo: host })
    return { wrapper: mount_, host }
  }

  it('a tecla 1 escolhe a resposta mesmo com o diálogo da própria página aberto', () => {
    const { wrapper } = inDialog(asked([bank]))
    const { handled } = press(wrapper, '1')
    expect(handled).toBe(true)
    expect(answers(wrapper)).toEqual([{ text: 'Postgres', answers: 'e7', skipped: [] }])
  })

  it('vale também com diálogos aninhados em volta (a gaveta dentro de outra camada)', () => {
    const { wrapper } = inDialog(asked([bank]), 2)
    expect(press(wrapper, '2').handled).toBe(true)
    expect(answers(wrapper)).toEqual([{ text: 'SQLite', answers: 'e7', skipped: [] }])
  })

  it('um menu aberto dentro da página continua bloqueando as teclas', () => {
    const { wrapper, host } = inDialog(asked([bank]))
    const menu = document.createElement('div')
    menu.setAttribute('role', 'menu')
    host.appendChild(menu)
    expect(press(wrapper, '1').handled).toBe(false)
    expect(answers(wrapper)).toEqual([])
  })

  it('outro diálogo aberto por cima (que não contém a pergunta) também bloqueia', () => {
    const { wrapper } = inDialog(asked([bank]))
    const other = document.createElement('div')
    other.setAttribute('role', 'dialog')
    document.body.appendChild(other)
    expect(press(wrapper, '1').handled).toBe(false)
    expect(answers(wrapper)).toEqual([])
  })

  it('sem diálogo em volta, um diálogo qualquer aberto bloqueia como antes', () => {
    const wrapper = mountQuestion(asked([bank]))
    const other = document.createElement('div')
    other.setAttribute('role', 'dialog')
    document.body.appendChild(other)
    expect(press(wrapper, '1').handled).toBe(false)
  })
})
