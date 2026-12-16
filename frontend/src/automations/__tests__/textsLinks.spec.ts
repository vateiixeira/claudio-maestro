import { describe, expect, it } from 'vitest'
import * as texts from '../textsLinks'
import { SETTINGS_NOTIFY_COULD_NOT_FINISH_DESCRIPTION, SETTINGS_NOTIFY_TASK_COMPLETE_DESCRIPTION } from '../../bots/textsSettings'

// Each constant against the literal of the plan (TX 7), so a text never changes by accident.
const LITERALS: Record<string, string> = {
  LINK_AUTOMATION: 'Automação',
  LINK_AUTOMATION_PAUSED: '{name} · pausada',
  LINK_AUTOMATION_GONE: 'Automação apagada',
  CHAT_KIND_AUTOMATION: 'Run de automação',
}

describe('textos dos links e das conversas de run', () => {
  it.each(Object.entries(LITERALS))('%s é o literal do plano', (name, literal) => {
    expect((texts as Record<string, unknown>)[name]).toBe(literal)
  })

  it('não tem constante sem literal conferido', () => {
    expect(Object.keys(texts).sort()).toEqual(Object.keys(LITERALS).sort())
  })

  it('as descrições das notificações do bot dizem automação', () => {
    expect(SETTINGS_NOTIFY_TASK_COMPLETE_DESCRIPTION).toBe('Quando uma conversa, uma automação ou um worker termina.')
    expect(SETTINGS_NOTIFY_COULD_NOT_FINISH_DESCRIPTION).toBe('Um run de automação ou um worker falha.')
  })
})
