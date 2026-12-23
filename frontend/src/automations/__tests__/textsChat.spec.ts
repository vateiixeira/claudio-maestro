import { describe, expect, it } from 'vitest'
import * as texts from '../textsChat'

// Each constant against the literal of the plan (TX 3), so a text never changes by accident.
const LITERALS: Record<string, string> = {
  SAVED_CREATED: 'Automação criada',
  SAVED_UPDATED: 'Automação alterada',
  SAVED_PAUSED_NOTE: 'pausada',
  SAVED_RESULTS_IN_RUNS: 'resultados em cada execução',
  SAVED_ON_AGENT: 'no {name}',
  CARD_LOADING: 'Carregando',
  CARD_DELETED: 'Esta automação foi apagada',
  CARD_LOAD_FAILED: 'Não deu para ler esta automação',
  CARD_WHEN: 'Quando',
  CARD_RUNS_IN: 'Roda em',
  CARD_RESULTS: 'Resultados',
  CARD_RESULTS_EACH_RUN: 'Em cada execução',
  CARD_AGENT: 'Agente',
  CARD_RECENT_RUNS: 'Execuções recentes',
  CARD_NO_RUNS: 'Nenhuma execução ainda',
  CARD_EDIT_IN_CHAT: 'Editar no chat',
  CARD_EDIT_DRAFT: 'Mude “{name}” para que ',
  CARD_OPEN_PAGE: 'Abrir página',
  RUN_LEAD_SCHEDULED: 'Agendada',
  RUN_LEAD_MANUAL: 'Rodar agora',
  RUN_LEAD_WAIT_OVER: 'Espera encerrada',
  RUN_LEAD_EVENT: 'Evento',
  RUN_QUEUED_STATUS: 'Na fila',
  RUN_COULD_NOT_START: 'Não começou',
  RUN_SEND_AGAIN: 'Enviar de novo',
  RUN_SENT_AGAIN: 'Enviado de novo',
  RUN_ERROR: 'Erro',
  RUN_INSTRUCTIONS: 'Instruções',
  RUN_SHOW_ALL: 'Mostrar tudo',
  RUN_SHOW_LESS: 'Mostrar menos',
  RUN_COPY_INSTRUCTIONS: 'Copiar instruções',
  RUN_DEADLINE_REACHED: 'Prazo atingido',
  RUN_DUE_RAN: 'prevista {due}, rodou {ran}',
  RUN_DUE: 'Prevista {time}',
  RUN_ACCESSIBLE: 'Execução de automação. {label}: {name}. {reason}.',
  WAIT_WAITING: 'Esperando',
  WAIT_CANCELLED: 'Cancelada',
  WAIT_HAPPENED: 'Aconteceu',
  WAIT_NOTHING_BY: 'Nada até {time}',
  WAIT_AFTER_30_DAYS: 'Depois de 30 dias',
  WAIT_WAITS_FOR: 'Espera por',
  WAIT_THEN: 'Depois',
  WAIT_THEN_ONCE: 'Roda uma vez, quando acontecer',
  WAIT_THEN_AT: 'Roda uma vez às {time}',
  WAIT_THEN_ONCE_BY: 'Roda uma vez; às {time} se nada chegou',
  RESULT_FINISHED: 'Terminou',
  RESULT_COULD_NOT_FINISH: 'Não conseguiu terminar',
  RESULT_READ: '{name} leu isto com a sua próxima mensagem.',
  RESULT_NOT_READ: '{name} ainda não leu isto. Vai com a sua próxima mensagem.',
  RESULT_CLEARED: 'Chegou antes de o chat ser limpo. Não vai para {name}.',
  RESULT_OPEN_RUN: 'Abrir execução',
}

describe('automations/textsChat', () => {
  it('cada constante é igual ao literal do plano', () => {
    for (const [name, literal] of Object.entries(LITERALS)) {
      expect(texts[name as keyof typeof texts], name).toBe(literal)
    }
  })

  it('não há constante sem literal no plano', () => {
    expect(Object.keys(texts).sort()).toEqual(Object.keys(LITERALS).sort())
  })
})
