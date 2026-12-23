import { describe, expect, it } from 'vitest'
import * as texts from '../../../automations/textsPanel'

// Each constant against the literal of the plan (TX 2), so a text never changes by accident.
const LITERALS: Record<string, unknown> = {
  GROUP_TITLE: 'Automações',
  GROUP_NEW: 'Nova automação',
  GROUP_NEW_DRAFT: 'Configure uma automação que ',
  GROUP_ALL: 'Todas as {count} automações',
  GROUP_PAUSED_COUNT: '{count} pausadas',
  GROUP_PAUSED_COUNT_ONE: '1 pausada',
  GROUP_EMPTY: 'Peça a {name} no chat para rodar algo numa agenda ou quando algo acontecer.',
  GROUP_FOLD: 'Recolher Automações',
  GROUP_UNFOLD: 'Expandir Automações',
  ROW_MORE: 'Mais',
  ROW_FAILED: 'Falhou',
  ROW_RUNNING: 'Rodando',
  ROW_DELETING: 'Apagando…',
  ROW_NEXT: 'Próximo',
  WAIT_CANCEL_NAMED: 'Cancelar a espera por {name}',
  HEADER_RUNNING: 'Rodando {name}',
  HEADER_IDLE: 'Disponível',
  HEADER_IDLE_NEXT: 'Disponível, próximo {when}, {name}',
}

describe('automations/textsPanel', () => {
  it('cada constante é igual ao literal do plano', () => {
    for (const [name, literal] of Object.entries(LITERALS)) {
      expect(texts[name as keyof typeof texts], name).toEqual(literal)
    }
  })

  it('não há constante sem literal no plano', () => {
    expect(Object.keys(texts).sort()).toEqual(Object.keys(LITERALS).sort())
  })
})
