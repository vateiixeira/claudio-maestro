import { describe, expect, it } from 'vitest'
import { buildActivity } from '../itemActivity'
import { parseLinkWords } from '../itemLinks'
import { makeBotItem } from '../../test/factories'
import type { BotItemEvent } from '../../types/api'

const T = 1_790_000_000_000
const bot = { kind: 'bot' as const, botId: 'b1' }

function ev(n: number, kind: BotItemEvent['kind'], data: Record<string, unknown> = {}, extra: Partial<BotItemEvent> = {}): BotItemEvent {
  return { id: `e${n}`, kind, actor: bot, data, at: T + n * 60_000, ...extra }
}

const texts = (events: BotItemEvent[]) =>
  buildActivity(makeBotItem(), events, (id) => (id === 'b1' ? 'Ana' : null), T).map((row) => (row.type === 'line' ? row.text : row.type))

describe('Atividade: automações', () => {
  it('"wait_ended" mostra as palavras que o backend devolveu, sem quem', () => {
    const words = 'A wait Resposta da Nora acordou quando github.pr_merged · chat chat-7'
    expect(texts([ev(1, 'wait_ended', { id: 'a1' }, { actor: { kind: 'maestro' }, words })])).toEqual([words])
  })

  it('"wait_ended" sem palavras legíveis não vira linha', () => {
    expect(texts([ev(1, 'wait_ended', { id: 'a1' }, { words: '' }), ev(2, 'wait_ended', { id: 'a1' })])).toEqual([])
  })

  it('"linked" com automação usa o nome que o evento guardou', () => {
    expect(texts([ev(1, 'linked', { links: ['automation:a1'], automations: [{ id: 'a1', name: 'Resposta da Nora' }] })]))
      .toEqual(['Ana vinculou Resposta da Nora'])
  })

  it('"linked" mistura links, e uma automação sem nome leva "Automação"', () => {
    expect(texts([ev(1, 'linked', {
      links: ['url:https://exemplo.com/x', 'automation:a1', 'automation:a2'],
      automations: [{ id: 'a1', name: 'Lembrete' }, { id: 'a2', name: null }],
    })])).toEqual(['Ana vinculou exemplo.com, Lembrete, Automação'])
  })

  it('"linked" de automação sem a lista de fatos leva "Automação"', () => {
    expect(texts([ev(1, 'linked', { links: ['automation:a1'] })])).toEqual(['Ana vinculou Automação'])
  })

  it('parseLinkWords entende "automation:" e continua recusando o que os chips não desenham', () => {
    expect(parseLinkWords('automation:a1')).toMatchObject({ kind: 'automation', ref: 'a1', label: 'Automação', href: null })
    expect(parseLinkWords('automation:a1', 'Lembrete')?.label).toBe('Lembrete')
    expect(parseLinkWords('dispatch:d1')).toBeNull()
  })
})
