import { describe, expect, it } from 'vitest'
import * as texts from '../texts'

// Each constant against the literal of the plan (TX 1), so a text never changes by accident.
const LITERALS: Record<string, unknown> = {
  WHEN_IN_MINUTES: 'em {n} min',
  WHEN_TODAY_AT: 'Hoje às {time}',
  WHEN_TOMORROW_AT: 'Amanhã às {time}',
  WHEN_TOMORROW_SHORT: 'amanhã {time}',
  RAN_AT: 'Rodou {time}',
  RAN_YESTERDAY: 'Rodou ontem',
  NEXT_AT_ARIA: 'próximo {time}',
  RUN_STATUS: {
    pending: 'Na fila',
    dispatching: 'Iniciando',
    dispatched: 'Em andamento',
    completed: 'Deu certo',
    skipped_precheck: 'Pulada pela checagem',
    skipped_missed: 'Pulada',
    skipped_unavailable: 'Indisponível',
    skipped_needs_interactive_auth: 'Precisa de credenciais',
    dispatch_failed: 'Falhou',
  },
  TRIGGER_LABEL: { scheduled: 'Agendada', manual: 'A pedido', event: 'Evento' },
  RUN_NOW: 'Rodar agora',
  RUN_QUEUED: 'Execução na fila.',
  PAUSE: 'Pausar',
  RESUME: 'Retomar',
  PAUSE_NAMED: 'Pausar {name}',
  RESUME_NAMED: 'Retomar {name}',
  PAUSED: 'Pausada',
  ACTIVE: 'Ativa',
  DELETE: 'Apagar',
  CANCEL: 'Cancelar',
  OPEN_ON_PAGE: 'Abrir na página de automações',
  OPEN_AUTOMATION: 'Abrir automação',
  RUNS_ON_EVENTS: 'Quando algo acontece',
  BOT_TARGET: 'Bot, {name}',
  DELETED_BOT: 'Bot apagado',
  RUNS_IN_NEW: 'Uma conversa nova a cada vez',
  RUNS_IN_HOME: 'Chat de {name}',
  RUNS_IN_UNTITLED: 'Uma conversa sem título',
  RESULTS_CHAT: 'Chat',
  RESULTS_NONE: 'Nenhum lugar',
  AGENT_SAME: 'Igual a {name}',
  WAIT_UNTIL: 'Até {time}',
  WAIT_NO_DEADLINE: 'Sem prazo',
  LOAD_FAILED: 'Não deu para ler as automações.',
  DELETE_TITLE: 'Apagar a automação “{name}”?',
  DELETE_BOT_BODY: 'O histórico de execuções também é apagado.',
  DELETE_PROJECT_BODY: 'O histórico de execuções também é apagado. As conversas que ela abriu continuam.',
  DELETE_DONT_ASK: 'Não perguntar de novo',
  DELETE_SKIP_NOTICE: 'Esta confirmação não vai mais aparecer. Dá para mudar em Preferências.',
  DELETE_FAILED: 'Não deu para apagar {name}',
  PREFS_ASK_DELETE_AUTOMATION: 'Perguntar antes de apagar uma automação',
  PREFS_ASK_DELETE_AUTOMATION_HELP: 'O histórico de execuções também é apagado.',
  RUN_FAILURE_FALLBACK: 'A execução falhou.',
  PAUSED_NOTICE: '{name}: pausada.',
  RESUMED_NOTICE: '{name}: ativa de novo.',
  UNDO: 'Desfazer',
}

describe('automations/texts', () => {
  it('cada constante é igual ao literal do plano', () => {
    for (const [name, literal] of Object.entries(LITERALS)) {
      expect(texts[name as keyof typeof texts], name).toEqual(literal)
    }
  })

  it('não há constante sem literal no plano', () => {
    expect(Object.keys(texts).sort()).toEqual(Object.keys(LITERALS).sort())
  })
})
