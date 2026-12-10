import { beforeEach, describe, expect, it } from 'vitest'
import type { BotItemDecision } from '../../types/api'
import {
  answerText,
  dropHeld,
  heldOf,
  holdPick,
  holdSkip,
  noteQuestion,
  orderedOptions,
  questionContext,
  questionLine,
  resetHeld,
  skippedLines,
} from '../itemAsk'

// The cases are the ones `items_store.question_line` gives (checked against the backend).
describe('questionLine', () => {
  it.each([
    ['Posso apagar a pasta?', 'Posso apagar a pasta?'],
    ['\n  \nPrimeira linha\nSegunda', 'Primeira linha'],
    ['## Qual **banco** usar?', 'Qual banco usar?'],
    ['- escolha um', 'escolha um'],
    ['3. terceira', 'terceira'],
    ['2) segunda', 'segunda'],
    ['> citação aqui', 'citação aqui'],
    ['Veja [o guia](http://x.y/z) agora', 'Veja o guia agora'],
    ['![logo](u.png) legenda', 'logo legenda'],
    ['__negrito__ e `código`', 'negrito e código'],
    ['   \n\t\n', ''],
    ['', ''],
    ['#semespaço', '#semespaço'],
    ['* item **a** e **b**', 'item a e b'],
    ['Use `a` ou `b`?', 'Use a ou b?'],
  ])('%j vira %j', (prompt, expected) => {
    expect(questionLine(prompt)).toBe(expected)
  })
})

const one: BotItemDecision[] = [{ prompt: 'Qual banco?', options: [{ label: 'SQLite' }, { label: 'Postgres' }] }]
const several: BotItemDecision[] = [
  { prompt: '## Qual **banco**?', options: [{ label: 'SQLite' }, { label: 'Postgres' }], recommended: 1 },
  { prompt: 'Quais ambientes?', options: [{ label: 'dev' }, { label: 'prod' }], multi: true },
  { prompt: 'Posso apagar `tmp`?', options: [{ label: 'Sim' }, { label: 'Não' }] },
]

describe('answerText', () => {
  it('com uma decisão é o rótulo', () => {
    expect(answerText(one, new Map([[0, 'SQLite']]))).toBe('SQLite')
  })

  it('com uma decisão multi junta os rótulos com vírgula', () => {
    const multi: BotItemDecision[] = [{ ...one[0]!, multi: true }]
    expect(answerText(multi, new Map([[0, ['SQLite', 'Postgres']]]))).toBe('SQLite, Postgres')
  })

  it('com várias decisões é uma linha "pergunta → resposta" por decisão respondida, na ordem das decisões', () => {
    const picks = new Map<number, string | string[]>([
      [2, 'Não'],
      [0, 'Postgres'],
      [1, ['dev', 'prod']],
    ])
    expect(answerText(several, picks)).toBe('Qual banco? → Postgres\nQuais ambientes? → dev, prod\nPosso apagar tmp? → Não')
  })

  it('com várias decisões deixa de fora as sem resposta', () => {
    expect(answerText(several, new Map([[2, 'Sim']]))).toBe('Posso apagar tmp? → Sim')
  })

  it('uma multi sem nenhum marcado não conta como resposta', () => {
    expect(answerText(several, new Map<number, string | string[]>([[0, 'SQLite'], [1, []]]))).toBe('Qual banco? → SQLite')
  })

  it('sem respostas devolve texto vazio', () => {
    expect(answerText(one, new Map())).toBe('')
    expect(answerText(several, new Map())).toBe('')
  })

  it('com uma só decisão aberta entre várias ainda nomeia a pergunta (o backend casa pela linha)', () => {
    expect(answerText(several, new Map([[1, ['dev']]]))).toBe('Quais ambientes? → dev')
  })
})

describe('skippedLines', () => {
  it('devolve a linha das decisões abertas sem resposta', () => {
    expect(skippedLines(several, [0, 1, 2], new Map([[1, ['dev']]]))).toEqual(['Qual banco?', 'Posso apagar tmp?'])
  })

  it('ignora as que não estão abertas', () => {
    expect(skippedLines(several, [2], new Map())).toEqual(['Posso apagar tmp?'])
  })

  it('uma multi vazia conta como sem resposta', () => {
    expect(skippedLines(several, [1], new Map<number, string | string[]>([[1, []]]))).toEqual(['Quais ambientes?'])
  })

  it('tudo respondido não pula nada', () => {
    expect(skippedLines(one, [0], new Map([[0, 'SQLite']]))).toEqual([])
  })
})

describe('orderedOptions', () => {
  it('põe a recomendada primeiro e mantém a ordem das outras', () => {
    const decision: BotItemDecision = { prompt: 'q', options: [{ label: 'a' }, { label: 'b', detail: 'd' }, { label: 'c' }], recommended: 2 }
    expect(orderedOptions(decision)).toEqual([
      { label: 'c', recommended: true },
      { label: 'a', recommended: false },
      { label: 'b', detail: 'd', recommended: false },
    ])
  })

  it('sem recomendada mantém a ordem', () => {
    expect(orderedOptions(one[0]!).map((o) => o.label)).toEqual(['SQLite', 'Postgres'])
  })
})

describe('questionContext', () => {
  it('é o que vem antes da primeira decisão no texto da pergunta', () => {
    const text = 'Preciso decidir três coisas.\n\n1. ## Qual **banco**?\n   - SQLite\n\n2. Quais ambientes?'
    const decisions: BotItemDecision[] = [{ prompt: '## Qual **banco**?', options: [] }, { prompt: 'Quais ambientes?', options: [] }]
    expect(questionContext(text, decisions)).toBe('Preciso decidir três coisas.')
  })

  it('com uma decisão a cabeça não é numerada', () => {
    expect(questionContext('Contexto aqui.\n\nQual banco?\n   - SQLite', one)).toBe('Contexto aqui.')
  })

  it('sem contexto devolve vazio', () => {
    expect(questionContext('Qual banco?\n   - SQLite', one)).toBe('')
  })

  it('se não acha a decisão no texto não mostra o texto inteiro', () => {
    expect(questionContext('algo sem relação', one)).toBe('')
  })
})

describe('respostas guardadas', () => {
  beforeEach(resetHeld)

  it('guarda por item e por pergunta', () => {
    holdPick('it1', 'e7', 0, 'SQLite')
    holdPick('it1', 'e9', 0, 'Postgres')
    holdPick('it2', 'e7', 0, 'x')
    expect(heldOf('it1', 'e7').picks).toEqual({ 0: 'SQLite' })
    expect(heldOf('it1', 'e9').picks).toEqual({ 0: 'Postgres' })
    expect(heldOf('it2', 'e7').picks).toEqual({ 0: 'x' })
  })

  it('escolher tira o pulo e pular tira a escolha', () => {
    holdSkip('it1', 'e7', 1)
    expect(heldOf('it1', 'e7').skips).toEqual([1])
    holdPick('it1', 'e7', 1, 'dev')
    expect(heldOf('it1', 'e7')).toEqual({ picks: { 1: 'dev' }, skips: [] })
    holdSkip('it1', 'e7', 1)
    expect(heldOf('it1', 'e7')).toEqual({ picks: {}, skips: [1] })
  })

  it('sem nada guardado devolve vazio e dropHeld esquece', () => {
    expect(heldOf('it1', 'e7')).toEqual({ picks: {}, skips: [] })
    holdPick('it1', 'e7', 0, 'a')
    dropHeld('it1', 'e7')
    expect(heldOf('it1', 'e7').picks).toEqual({})
  })
})

describe('noteQuestion', () => {
  beforeEach(resetHeld)
  const q = (eventId: string) => ({ eventId, text: 't', gist: 'g' })

  it('devolve a pergunta anterior quando o evento muda', () => {
    expect(noteQuestion('it1', q('e7'))).toBeNull()
    expect(noteQuestion('it1', q('e7'))).toBeNull()
    expect(noteQuestion('it1', q('e9'))?.eventId).toBe('e7')
  })

  it('esquece quando a pergunta some', () => {
    noteQuestion('it1', q('e7'))
    expect(noteQuestion('it1', null)).toBeNull()
    expect(noteQuestion('it1', q('e9'))).toBeNull()
  })
})
