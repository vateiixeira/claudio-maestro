import { describe, expect, it } from 'vitest'
import * as texts from '../textsRuns'

// Each constant against the literal of the plan (TX 5), so a text never changes by accident.
const LITERALS: Record<string, string> = {
  HISTORY_SUMMARY: '{count} runs · {completed} concluídos',
  HISTORY_COL_RUN: 'Run',
  HISTORY_COL_RESULT: 'Resultado',
  HISTORY_EMPTY: 'Nenhum run ainda.',
  HISTORY_MORE: 'Carregar mais',
  RUN_TITLE: 'Run #{number}',
  RUN_RERUN: 'Rodar de novo',
  RUN_SCHEDULED_AT: 'Agendado {time}',
  RUN_STARTED_AT: 'Iniciado {time}',
  RUN_FAILED: 'O run falhou.',
  RUN_OUTPUT: 'Saída',
  RUN_NO_OUTPUT: 'Sem saída.',
  RUN_OUTPUT_TRUNCATED: 'Saída cortada em 8.000 caracteres.',
  RUN_PRECHECK: 'Precheck',
  RUN_PRECHECK_EXIT: 'Saiu com o código {code}',
  RUN_VIEW_CONVERSATION: 'Ver conversa',
  RUN_ANSWERED_IN_CHAT: 'Respondido na conversa do bot',
  RUN_NOT_FOUND: 'Este run não existe mais',
  RUN_LATEST_OUTPUT: 'Última saída salva',
}

describe('textos do histórico e da página do run', () => {
  it('cada constante vale o literal do plano', () => {
    for (const [name, literal] of Object.entries(LITERALS)) expect((texts as Record<string, unknown>)[name], name).toBe(literal)
  })

  it('não há constante fora do plano', () => {
    expect(Object.keys(texts).sort()).toEqual(Object.keys(LITERALS).sort())
  })
})
