import { describe, expect, it } from 'vitest'
import { secondLine } from '../secondLine'
import { makeBot, makeBotOverview } from '../../test/factories'

describe('segunda linha do bot', () => {
  it('pausado vence tudo', () => {
    const bot = makeBot({ paused: true, description: 'Cuida da agenda.' })
    const overview = makeBotOverview({ needsYou: 2, replying: true, working: 3 })
    expect(secondLine(bot, overview)).toEqual({ kind: 'paused', text: 'Pausado' })
  })

  it('precisa de você vence responder, trabalhar e a descrição, no singular e no plural', () => {
    const bot = makeBot({ description: 'Cuida da agenda.' })
    expect(secondLine(bot, makeBotOverview({ needsYou: 1, replying: true, working: 3 }))).toEqual({ kind: 'needs_you', text: '1 precisa de você' })
    expect(secondLine(bot, makeBotOverview({ needsYou: 2 }))).toEqual({ kind: 'needs_you', text: '2 precisam de você' })
  })

  it('responder vence trabalhar e a descrição', () => {
    const bot = makeBot({ description: 'Cuida da agenda.' })
    expect(secondLine(bot, makeBotOverview({ replying: true, working: 3 }))).toEqual({ kind: 'replying', text: 'Respondendo' })
  })

  it('trabalhando vence a descrição, e o texto não muda com o número', () => {
    const bot = makeBot({ description: 'Cuida da agenda.' })
    expect(secondLine(bot, makeBotOverview({ working: 1 }))).toEqual({ kind: 'working', text: '1 trabalhando' })
    expect(secondLine(bot, makeBotOverview({ working: 4 }))).toEqual({ kind: 'working', text: '4 trabalhando' })
  })

  it('sem nada acontecendo mostra a descrição do SOUL.md', () => {
    expect(secondLine(makeBot({ description: 'Cuida da agenda.' }), makeBotOverview())).toEqual({ kind: 'description', text: 'Cuida da agenda.' })
  })

  it('sem descrição não tem segunda linha', () => {
    expect(secondLine(makeBot({ description: null }), makeBotOverview())).toEqual({ kind: null, text: '' })
    expect(secondLine(makeBot({ description: '   ' }), makeBotOverview())).toEqual({ kind: null, text: '' })
  })

  it('sem o resumo ainda, só o que o bot já diz de si', () => {
    expect(secondLine(makeBot({ description: 'Oi.' }), undefined)).toEqual({ kind: 'description', text: 'Oi.' })
    expect(secondLine(makeBot({ paused: true }), undefined).kind).toBe('paused')
  })
})
