import { describe, expect, it } from 'vitest'
import { botSort } from '../botSort'
import { makeBot, makeBotOverview } from '../../test/factories'
import type { BotOverview } from '../../types/api'

const old = makeBot({ id: 'old', name: 'Zélia', created_at: 100, sidebar_order: null })
const mid = makeBot({ id: 'mid', name: 'ana', created_at: 200, sidebar_order: null })
const young = makeBot({ id: 'young', name: 'Álvaro', created_at: 300, sidebar_order: null })
const bots = [old, mid, young]
const none: Record<string, BotOverview> = {}
const ids = (list: { id: string }[]) => list.map((b) => b.id)

describe('botSort', () => {
  it('manual: primeiro os que têm posição, em ordem, e depois os mais novos', () => {
    const first = makeBot({ id: 'first', created_at: 10, sidebar_order: 0 })
    const second = makeBot({ id: 'second', created_at: 20, sidebar_order: 1 })
    expect(ids(botSort([old, second, young, first], none, 'manual'))).toEqual(['first', 'second', 'young', 'old'])
  })

  it('manual sem posições: o mais novo primeiro', () => {
    expect(ids(botSort(bots, none, 'manual'))).toEqual(['young', 'mid', 'old'])
  })

  it('recent: pela criação, do mais novo ao mais antigo', () => {
    expect(ids(botSort([mid, old, young], none, 'recent'))).toEqual(['young', 'mid', 'old'])
  })

  it('name: pelo nome em português, sem distinguir acento nem maiúscula', () => {
    expect(ids(botSort(bots, none, 'name'))).toEqual(['young', 'mid', 'old'])
    const b = makeBot({ id: 'b', name: 'beto' })
    const e = makeBot({ id: 'e', name: 'Édson' })
    const d = makeBot({ id: 'd', name: 'Davi' })
    expect(ids(botSort([e, d, b], none, 'name'))).toEqual(['b', 'd', 'e'])
  })

  it('activity: a atividade mais recente primeiro, quem não tem por último', () => {
    const overview = {
      old: makeBotOverview({ botId: 'old', lastActivityAt: 900 }),
      mid: makeBotOverview({ botId: 'mid', lastActivityAt: 500 }),
    }
    expect(ids(botSort(bots, overview, 'activity'))).toEqual(['old', 'mid', 'young'])
  })

  it('activity: quem precisa de você vem antes, como diz o texto da opção', () => {
    const overview = {
      old: makeBotOverview({ botId: 'old', lastActivityAt: 900 }),
      mid: makeBotOverview({ botId: 'mid', lastActivityAt: 100, needsYou: 2 }),
    }
    expect(ids(botSort(bots, overview, 'activity'))).toEqual(['mid', 'old', 'young'])
  })

  it('activity: empate na atividade desempata pelo mais novo', () => {
    expect(ids(botSort(bots, none, 'activity'))).toEqual(['young', 'mid', 'old'])
  })

  it('ocultar pausados tira os pausados em qualquer modo', () => {
    const paused = makeBot({ id: 'p', paused: true, created_at: 400 })
    const all = [...bots, paused]
    for (const mode of ['manual', 'activity', 'recent', 'name'] as const) {
      expect(ids(botSort(all, none, mode, { hidePaused: true }))).not.toContain('p')
      expect(ids(botSort(all, none, mode))).toContain('p')
    }
  })

  it('não altera a lista recebida', () => {
    const input = [old, mid, young]
    botSort(input, none, 'name')
    expect(ids(input)).toEqual(['old', 'mid', 'young'])
  })
})
