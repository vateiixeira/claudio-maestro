import { describe, expect, it } from 'vitest'
import type { ConversationItem } from '../../types/conversation'
import { hasEvents, hasWaitRow, waitEndedCard, waitEndedIsCovered } from '../waitState'

const facts = (id: string, once: { by?: number } | null) => ({ id, name: id, dtstart: 1, rrule: '', on: null, botId: 'b1', once })
const saved = (id: string, once: { by?: number } | null): ConversationItem => ({
  type: 'notice', id: `s-${id}`, level: 'info', text: '', presentation: 'automation-saved',
  automation_card: { presentation: 'automation-saved', kind: 'created', automation: facts(id, once) },
})
const ended = (id: string): ConversationItem => ({
  type: 'notice', id: `e-${id}`, level: 'info', text: '', presentation: 'wait-ended',
  automation_card: { presentation: 'wait-ended', ending: { kind: 'event', at: 1 }, automation: facts(id, {}), at: 1 },
})

describe('waitState', () => {
  it('acha o cartão de fim da mesma automação e só dela', () => {
    const items = [ended('a2'), ended('a1')]
    expect(waitEndedCard(items, 'a1')?.automation.id).toBe('a1')
    expect(waitEndedCard(items, 'a3')).toBeNull()
  })

  it('a linha da espera é um automation-saved com once', () => {
    expect(hasWaitRow([saved('a1', { by: 5 })], 'a1')).toBe(true)
    expect(hasWaitRow([saved('a1', null)], 'a1')).toBe(false)
    expect(hasWaitRow([saved('a2', {})], 'a1')).toBe(false)
  })

  it('o cartão de fim é coberto quando a linha da espera está no chat', () => {
    const card = waitEndedCard([ended('a1')], 'a1')!
    expect(waitEndedIsCovered([saved('a1', {}), ended('a1')], card)).toBe(true)
    expect(waitEndedIsCovered([ended('a1')], card)).toBe(false)
  })

  it('hasEvents', () => {
    expect(hasEvents([{}])).toBe(true)
    expect(hasEvents([])).toBe(false)
    expect(hasEvents(null)).toBe(false)
  })
})
