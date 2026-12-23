import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import BotItemActivity from '../BotItemActivity.vue'
import BotItemCommentImage from '../BotItemCommentImage.vue'
import { formatSnoozeTime } from '../../../../bots/itemSnooze'
import type { PendingComment } from '../../../../bots/itemComments'
import { useBotsStore } from '../../../../stores/bots'
import { makeBot, makeBotItem } from '../../../../test/factories'
import type { BotItem, BotItemEvent } from '../../../../types/api'

enableAutoUnmount(afterEach)

let pinia: Pinia
let fetchMock: ReturnType<typeof vi.fn>
let created: string[] = []
let revoked: string[] = []

const T = 1_790_000_000_000
const bot = { kind: 'bot' as const, botId: 'b1' }
const owner = { kind: 'owner' as const }

function ev(n: number, kind: BotItemEvent['kind'], data: Record<string, unknown> = {}, actor: BotItemEvent['actor'] = bot, at = T + n * 60_000): BotItemEvent {
  return { id: `e${n}`, kind, actor, data, at }
}

function mountActivity(events: BotItemEvent[], extra: { item?: BotItem; pending?: PendingComment[]; hasEarlier?: boolean } = {}) {
  return mount(BotItemActivity, {
    props: { item: extra.item ?? makeBotItem(), events, pending: extra.pending ?? [], hasEarlier: extra.hasEarlier ?? false },
    global: { plugins: [pinia] },
  })
}

const lines = (wrapper: ReturnType<typeof mountActivity>) => wrapper.findAll('[data-test="activity-line"]').map((l) => l.text())

function pending(overrides: Partial<PendingComment> = {}): PendingComment {
  return { requestId: 'r1', text: 'Meu comentário', images: [], answers: null, plain: false, skipped: [], at: T, sending: false, ...overrides }
}

beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
  useBotsStore().bots = [makeBot({ id: 'b1', name: 'Ana' }), makeBot({ id: 'b2', name: 'Bia' })]
  created = []
  revoked = []
  fetchMock = vi.fn(async () => new Response(new Blob(['x'], { type: 'image/png' }), { status: 200 }))
  vi.stubGlobal('fetch', fetchMock)
  URL.createObjectURL = vi.fn(() => { const url = `blob:img${created.length}`; created.push(url); return url })
  URL.revokeObjectURL = vi.fn((url: string) => { revoked.push(url) })
})
afterEach(() => vi.unstubAllGlobals())

describe('atividade: uma linha por evento, "{quem} {frase}"', () => {
  it('criação, com e sem Espera você', () => {
    const wrapper = mountActivity([ev(1, 'made', { title: 'x', status: 'planned' }), ev(2, 'made', { title: 'x', status: 'needs_you' })])
    expect(lines(wrapper)).toEqual(['Ana adicionou este item', 'Ana adicionou este item, que espera você'])
  })

  it('mudanças de status, com a nota depois de dois-pontos', () => {
    const wrapper = mountActivity([
      ev(1, 'status', { from: 'planned', to: 'working' }),
      ev(2, 'status', { from: 'working', to: 'waiting', note: 'a revisão do Caio' }, owner),
      ev(3, 'status', { from: 'waiting', to: 'done', note: 'tudo certo' }),
      ev(4, 'status', { from: 'done', to: 'canceled' }),
      ev(5, 'status', { from: 'canceled', to: 'planned' }, owner),
    ])
    expect(lines(wrapper)).toEqual([
      'Ana moveu este item para Em andamento',
      'Você moveu este item para Aguardando: a revisão do Caio',
      'Ana marcou este item como feito: tudo certo',
      'Ana cancelou este item',
      'Você reabriu este item',
    ])
  })

  it('o status "in_progress" do fio também lê "Em andamento"', () => {
    expect(lines(mountActivity([ev(1, 'status', { from: 'planned', to: 'in_progress' })]))).toEqual(['Ana moveu este item para Em andamento'])
  })

  it('edição: uma frase por campo, com o antes e o depois recolhidos', async () => {
    const wrapper = mountActivity([
      ev(1, 'edited', { fields: { title: { from: 'Velho', to: 'Novo' }, description: { from: 'a', to: null }, doneMeans: { from: null, to: 'Pronto' } } }),
    ])
    expect(lines(wrapper).map((l) => l.replace(/Mostrar mais$/, ''))).toEqual(['Ana alterou o título', 'Ana alterou a descrição', 'Ana alterou o “Feito quando”'])
    expect(wrapper.find('[data-test="activity-diff"]').exists()).toBe(false)
    await wrapper.get('[data-test="activity-diff-toggle"]').trigger('click')
    const diff = wrapper.get('[data-test="activity-diff"]').text()
    expect(diff).toContain('Antes')
    expect(diff).toContain('Velho')
    expect(diff).toContain('Depois')
    expect(diff).toContain('Novo')
  })

  it('o antes ou o depois que não existe aparece como "(vazio)"', async () => {
    const wrapper = mountActivity([ev(1, 'edited', { fields: { doneMeans: { from: null, to: 'Pronto' } } })])
    await wrapper.get('[data-test="activity-diff-toggle"]').trigger('click')
    expect(wrapper.get('[data-test="activity-diff"]').text()).toContain('(vazio)')
  })

  it('vínculo: nomeia os links, e um evento só de workers não vira linha', () => {
    const wrapper = mountActivity([
      ev(1, 'linked', { links: ['pr:https://github.com/o/r/pull/3', 'url:https://exemplo.com/x'] }),
      ev(2, 'linked', { links: ['dispatch:d1'] }),
    ])
    expect(lines(wrapper)).toEqual(['Ana vinculou PR #3, exemplo.com'])
  })

  it('adiar, desadiar e adiamento que acabou antes da hora', () => {
    const until = Date.now() + 3 * 3_600_000
    const wrapper = mountActivity([
      ev(1, 'snoozed', { until }, owner),
      ev(2, 'snoozed', {}, owner),
      ev(3, 'unsnoozed', {}, owner),
      ev(4, 'unsnoozed', { early: true }, { kind: 'maestro' }),
    ])
    expect(lines(wrapper)).toEqual([
      `Você adiou este item até ${formatSnoozeTime(until, Date.now())}`,
      'Você adiou este item',
      'Você trouxe este item de volta',
      'Voltou do adiamento antes da hora',
    ])
  })

  it('quem escreveu: o Maestro, outro bot conhecido e um agente que não se conhece', () => {
    const wrapper = mountActivity([
      ev(1, 'status', { from: 'planned', to: 'working' }, { kind: 'maestro' }),
      ev(2, 'linked', { links: ['url:https://a.com'] }, { kind: 'bot', botId: 'b2' }),
      ev(3, 'linked', { links: ['url:https://b.com'] }, { kind: 'bot', botId: 'zz' }),
    ])
    expect(lines(wrapper)).toEqual([
      'Maestro moveu este item para Em andamento',
      'Bia vinculou a.com',
      'Outro agente vinculou b.com',
    ])
  })

  it('põe os eventos na ordem do número, mesmo que cheguem fora dela', () => {
    const wrapper = mountActivity([ev(10, 'made', { status: 'planned' }), ev(2, 'status', { from: 'planned', to: 'done' })])
    expect(lines(wrapper)).toEqual(['Ana marcou este item como feito', 'Ana adicionou este item'])
  })
})

describe('atividade: comentários', () => {
  it('mostra o nome, a hora e o texto em markdown, sem HTML cru', () => {
    const wrapper = mountActivity([
      ev(1, 'commented', { text: 'Veja **isto** <script>x</script>' }, owner),
      ev(2, 'commented', { text: 'Feito' }),
    ])
    const comments = wrapper.findAll('[data-test="activity-comment"]')
    expect(comments).toHaveLength(2)
    expect(comments[0]!.get('[data-test="comment-who"]').text()).toBe('Você')
    expect(comments[1]!.get('[data-test="comment-who"]').text()).toBe('Ana')
    expect(comments[0]!.find('time').exists()).toBe(true)
    expect(comments[0]!.attributes('aria-label')).toMatch(/^Você, /)
    expect(comments[0]!.get('strong').text()).toBe('isto')
    expect(comments[0]!.find('script').exists()).toBe(false)
  })

  it('as imagens vêm em blob, com o cabeçalho X-Maestro, e o objectURL é revogado ao sair', async () => {
    const wrapper = mountActivity([ev(5, 'commented', { text: 'Olha', images: [{ path: '/x/a.png', name: 'a.png', bytes: 3 }, { path: '/x/b.png', name: 'b.png', bytes: 3 }] }, owner)])
    await flushPromises()
    expect(fetchMock).toHaveBeenCalledTimes(2)
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit]
    expect(url).toBe('/api/bot-items/it1/events/e5/images/0')
    expect((init.headers as Record<string, string>)['X-Maestro']).toBe('1')
    expect((fetchMock.mock.calls[1] as [string])[0]).toBe('/api/bot-items/it1/events/e5/images/1')
    expect(wrapper.findAll('[data-test="comment-image"] img').map((i) => i.attributes('src'))).toEqual(created)
    wrapper.unmount()
    expect(revoked.sort()).toEqual([...created].sort())
  })

  it('uma imagem que não carrega diz isso, sem derrubar a linha', async () => {
    fetchMock.mockImplementation(async () => new Response(null, { status: 404 }))
    const wrapper = mountActivity([ev(5, 'commented', { text: 'Olha', images: [{ path: '/x/a.png', name: 'a.png', bytes: 3 }] }, owner)])
    await flushPromises()
    expect(wrapper.get('[data-test="comment-image-failed"]').text()).toBe('Não foi possível carregar a imagem.')
  })

  it('"Ainda sem comentários." só aparece sem nenhum comentário', () => {
    expect(mountActivity([ev(1, 'made', { status: 'planned' })]).find('[data-test="activity-no-comments"]').text()).toBe('Ainda sem comentários.')
    expect(mountActivity([ev(1, 'commented', { text: 'oi' }, owner)]).find('[data-test="activity-no-comments"]').exists()).toBe(false)
    expect(mountActivity([], { pending: [pending()] }).find('[data-test="activity-no-comments"]').exists()).toBe(false)
  })
})

describe('atividade: as linhas do worker', () => {
  const base = { kind: 'dispatch' as const, ref: 'd1', latest: null, sessionId: 's1', report: null, reason: null }

  it('um worker em andamento tem só a linha de início', () => {
    const item = makeBotItem({ links: [{ ...base, title: 'Revisor', state: 'working', startedAt: T, settledAt: null }] })
    const rows = mountActivity([], { item }).findAll('[data-test="activity-worker"]')
    expect(rows.map((r) => r.text())).toEqual(['Ajudante começou: Revisor'])
  })

  it('um worker concluído tem início e fim, com o assunto do relato', () => {
    const item = makeBotItem({
      links: [{ ...base, title: 'Revisor', state: 'completed', startedAt: T, settledAt: T + 5000, report: { subject: 'Revisei tudo', body: null } }],
    })
    const rows = mountActivity([], { item }).findAll('[data-test="activity-worker"]')
    expect(rows.map((r) => r.text())).toEqual(['Ajudante começou: Revisor', 'Ajudante terminou: Revisor Revisei tudo'])
  })

  it('um worker parado ou que falhou tem a linha "Worker parado" com o motivo depois do título', () => {
    const item = makeBotItem({
      links: [
        { ...base, ref: 'd1', title: 'Um', state: 'stopped', startedAt: T, settledAt: T + 1000, reason: 'parado pela pessoa' },
        { ...base, ref: 'd2', title: null, latest: 'd3', state: 'failed', startedAt: T + 10, settledAt: T + 2000, reason: null },
      ],
    })
    const texts = mountActivity([], { item }).findAll('[data-test="activity-worker"]').map((r) => r.text())
    expect(texts).toContain('Ajudante parou: Um - parado pela pessoa')
    expect(texts).toContain('Ajudante começou: dispatch:d3')
    expect(texts).toContain('Ajudante parou: dispatch:d3')
  })

  it('as linhas do worker entram na ordem do tempo, entre os eventos', () => {
    const item = makeBotItem({ links: [{ ...base, title: 'Revisor', state: 'working', startedAt: T + 90_000, settledAt: null }] })
    const wrapper = mountActivity([ev(1, 'made', { status: 'planned' }), ev(2, 'status', { from: 'planned', to: 'done' })], { item })
    const order = wrapper.findAll('[data-test="activity-line"], [data-test="activity-worker"]').map((r) => r.text())
    expect(order).toEqual(['Ana adicionou este item', 'Ajudante começou: Revisor', 'Ana marcou este item como feito'])
  })
})

describe('atividade: trocar de item com imagens de comentário', () => {
  it('a imagem do item anterior não fica: mesmo id de evento, outro item, outra imagem', async () => {
    const withImage = (uid: string) => [
      ev(5, 'commented', { text: `Olha ${uid}`, images: [{ path: '/x/a.png', name: 'a.png', bytes: 3 }] }, owner),
    ]
    const wrapper = mountActivity(withImage('A'), { item: makeBotItem({ uid: 'itA' }) })
    await flushPromises()
    expect(fetchMock.mock.calls.map((c) => (c as [string])[0])).toEqual(['/api/bot-items/itA/events/e5/images/0'])
    const first = created[0]!
    await wrapper.setProps({ item: makeBotItem({ uid: 'itB' }), events: withImage('B') })
    await flushPromises()
    expect(fetchMock.mock.calls.map((c) => (c as [string])[0])).toEqual([
      '/api/bot-items/itA/events/e5/images/0', '/api/bot-items/itB/events/e5/images/0',
    ])
    expect(revoked).toContain(first)
    expect(wrapper.findAll('[data-test="comment-image"] img').map((i) => i.attributes('src'))).toEqual([created[1]])
  })
})

describe('uma imagem de comentário recebe outra imagem', () => {
  it('lê a nova, revoga o objectURL da anterior e não deixa uma leitura velha vencer', async () => {
    const wrapper = mount(BotItemCommentImage, { props: { uid: 'itA', eventId: 'e5', index: 0 } })
    await flushPromises()
    const first = created[0]!
    await wrapper.setProps({ uid: 'itB' })
    await flushPromises()
    expect(fetchMock.mock.calls.map((c) => (c as [string])[0])).toEqual(['/api/bot-items/itA/events/e5/images/0', '/api/bot-items/itB/events/e5/images/0'])
    expect(revoked).toEqual([first])
    expect(wrapper.get('img').attributes('src')).toBe(created[1])
  })

  it('uma imagem velha que chega depois da troca é descartada', async () => {
    let releaseOld: (blob: Response) => void = () => {}
    fetchMock.mockImplementationOnce(() => new Promise<Response>((resolve) => { releaseOld = resolve }))
    const wrapper = mount(BotItemCommentImage, { props: { uid: 'itA', eventId: 'e5', index: 0 } })
    await wrapper.setProps({ uid: 'itB' })
    await flushPromises()
    releaseOld(new Response(new Blob(['old'], { type: 'image/png' })))
    await flushPromises()
    expect(created).toHaveLength(1)
    expect(wrapper.get('img').attributes('src')).toBe(created[0])
  })
})

describe('atividade: comentário não enviado', () => {
  it('mostra "Não enviado." com tentar de novo e descartar, que avisam o id do pedido', async () => {
    const wrapper = mountActivity([], { pending: [pending({ requestId: 'r7' })] })
    const row = wrapper.get('[data-test="activity-pending"]')
    expect(row.text()).toContain('Meu comentário')
    expect(row.text()).toContain('Não enviado.')
    await wrapper.get('[data-test="pending-retry"]').trigger('click')
    await wrapper.get('[data-test="pending-discard"]').trigger('click')
    expect(wrapper.emitted('retry')).toEqual([['r7']])
    expect(wrapper.emitted('discard')).toEqual([['r7']])
  })

  it('enquanto tenta de novo mostra "Enviando…", sem os botões', () => {
    const row = mountActivity([], { pending: [pending({ sending: true })] }).get('[data-test="activity-pending"]')
    expect(row.text()).toContain('Enviando…')
    expect(row.find('[data-test="pending-retry"]').exists()).toBe(false)
  })
})

describe('atividade: mostrar anteriores', () => {
  it('o botão só existe quando há eventos mais antigos escondidos e avisa a página', async () => {
    expect(mountActivity([]).find('[data-test="activity-more"]').exists()).toBe(false)
    const wrapper = mountActivity([], { hasEarlier: true })
    expect(wrapper.get('[data-test="activity-more"]').text()).toBe('Mostrar anteriores')
    await wrapper.get('[data-test="activity-more"]').trigger('click')
    expect(wrapper.emitted('more')).toHaveLength(1)
  })
})
