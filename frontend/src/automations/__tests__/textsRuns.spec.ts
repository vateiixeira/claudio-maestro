import { describe, expect, it } from 'vitest'
import * as texts from '../textsRuns'

// Each constant against the literal of the plan (TX 5), so a text never changes by accident.
const LITERALS: Record<string, string> = {
  HISTORY_RUNS: '{count} execuções',
  HISTORY_RUNS_ONE: '1 execução',
  HISTORY_OK: '{count} deram certo',
  HISTORY_OK_ONE: '1 deu certo',
  HISTORY_OK_NONE: 'nenhuma deu certo',
  HISTORY_COL_RUN: 'Execução',
  HISTORY_COL_RESULT: 'Resultado',
  HISTORY_EMPTY: 'Nenhuma execução ainda. Use Rodar agora na automação para ver a primeira.',
  HISTORY_MORE: 'Carregar mais',
  RUN_TITLE: 'Execução {number}',
  RUN_RERUN: 'Rodar de novo',
  RUN_SCHEDULED_AT: 'Prevista para {time}',
  RUN_STARTED_AT: 'Começou {time}',
  RUN_FAILED: 'A execução falhou.',
  RUN_OUTPUT: 'Resposta',
  RUN_NOTHING_TO_TELL: 'Rodou e não achou nada para contar.',
  RUN_NO_OUTPUT: 'Sem resposta guardada.',
  RUN_OUTPUT_TRUNCATED: 'Resposta cortada em 8.000 caracteres.',
  RUN_PRECHECK: 'Comando de checagem',
  RUN_PRECHECK_EXIT: 'Saiu com o código {code}',
  RUN_VIEW_CONVERSATION: 'Ver conversa',
  RUN_ANSWERED_IN_CHAT: 'Respondido na conversa do bot',
  RUN_NOT_FOUND: 'Esta execução não existe mais',
  RUN_LATEST_OUTPUT: 'Última resposta guardada',
  HISTORY_COL_WHEN: 'Quando',
  HISTORY_COL_WHY: 'Por quê',
  HISTORY_RESULTS: 'Como terminaram',
  RUN_PRECHECK_HELP: 'Roda antes da automação. Quando termina com erro, a execução é pulada.',
}

describe('textos do histórico e da página do run', () => {
  it('cada constante vale o literal do plano', () => {
    for (const [name, literal] of Object.entries(LITERALS)) expect((texts as Record<string, unknown>)[name], name).toBe(literal)
  })

  it('não há constante fora do plano', () => {
    expect(Object.keys(texts).sort()).toEqual(Object.keys(LITERALS).sort())
  })
})
