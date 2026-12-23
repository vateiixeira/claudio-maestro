import { describe, expect, it } from 'vitest'
import { makeBotItem } from '../../test/factories'
import type { BotItem } from '../../types/api'
import { chatQuestions } from '../chatQuestions'

const question = { eventId: 'e7', text: 'Posso?', gist: 'Posso?' }
const asked = (overrides: Partial<BotItem>) => makeBotItem({ status: 'needs_you', question, ...overrides })
const home = { botId: 'b1', homeId: 'home1' }

describe('perguntas de item que um chat mostra', () => {
  it('só as do próprio chat, na ordem em que a lista veio', () => {
    const items = [
      asked({ uid: 'a', chat: { id: 'home1', kind: 'home', title: null } }),
      asked({ uid: 'b', chat: { id: 'chat:lado', kind: 'chat', title: 'Lado' } }),
      asked({ uid: 'c', chat: { id: 'chat:home1', kind: 'home', title: null } }),
    ]
    expect(chatQuestions(items, { ...home, sessionId: 'home1' }).map((item) => item.uid)).toEqual(['a', 'c'])
    expect(chatQuestions(items, { ...home, sessionId: 'lado' }).map((item) => item.uid)).toEqual(['b'])
  })

  it('a de um chat que sumiu, ou de um Home Chat anterior, vai para o Home Chat atual', () => {
    const items = [
      asked({ uid: 'a', chat: { id: 'velho', kind: 'home', title: null } }),
      asked({ uid: 'b', chat: { id: 'apagado', kind: 'chat', title: null, gone: true } }),
    ]
    expect(chatQuestions(items, { ...home, sessionId: 'home1' }).map((item) => item.uid)).toEqual(['a', 'b'])
    expect(chatQuestions(items, { ...home, sessionId: 'velho' })).toEqual([])
  })

  it('deixa de fora outro bot e o item que só pede que a pessoa olhe', () => {
    const items = [
      asked({ uid: 'a', owner: { botId: 'b2', name: 'Bia' }, chat: { id: 'home1', kind: 'home', title: null } }),
      asked({ uid: 'b', question: null, chat: { id: 'home1', kind: 'home', title: null } }),
    ]
    expect(chatQuestions(items, { ...home, sessionId: 'home1' })).toEqual([])
  })
})
