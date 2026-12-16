// Texts shared by every screen of the automations (plan TX 1). One constant lives in one file; the other files import it.
import type { RunStatus } from '../types/automations'

// --- 1.1 Times ---
export const WHEN_IN_MINUTES = 'em {n} min'
export const WHEN_TODAY_AT = 'Hoje às {time}'
export const WHEN_TOMORROW_AT = 'Amanhã às {time}'
export const WHEN_TOMORROW_SHORT = 'amanhã {time}'
export const RAN_AT = 'Rodou {time}'
export const RAN_YESTERDAY = 'Rodou ontem'
export const NEXT_AT_ARIA = 'próximo {time}'

// --- 1.2 Status of a run ---
export const RUN_STATUS: Record<RunStatus, string> = {
  pending: 'Na fila',
  dispatching: 'Iniciando',
  dispatched: 'Lançado',
  completed: 'Concluído',
  skipped_precheck: 'Pulado pelo precheck',
  skipped_missed: 'Pulado',
  skipped_unavailable: 'Indisponível',
  skipped_needs_interactive_auth: 'Precisa de credenciais',
  dispatch_failed: 'Falhou',
}
export const TRIGGER_LABEL = { scheduled: 'Agendada', manual: 'Rodar agora', event: 'Evento' }

// --- 1.3 Common actions and notices ---
export const RUN_NOW = 'Rodar agora'
export const RUN_QUEUED = 'Run da automação na fila.'
export const PAUSE = 'Pausar'
export const RESUME = 'Retomar'
export const PAUSE_NAMED = 'Pausar {name}'
export const RESUME_NAMED = 'Retomar {name}'
export const PAUSED = 'Pausada'
export const ACTIVE = 'Ativa'
export const DELETE = 'Apagar'
export const CANCEL = 'Cancelar'
export const OPEN_ON_PAGE = 'Abrir na página de automações'
export const OPEN_AUTOMATION = 'Abrir automação'
export const RUNS_ON_EVENTS = 'Roda em eventos'
export const BOT_TARGET = 'Bot · {name}'
export const DELETED_BOT = 'Bot apagado'
export const RUNS_IN_NEW = 'Uma conversa nova a cada vez'
export const RUNS_IN_HOME = 'Chat de {name}'
export const RUNS_IN_UNTITLED = 'Um chat sem título'
export const RESULTS_CHAT = 'Chat'
export const RESULTS_NONE = 'Nenhum lugar'
export const AGENT_SAME = 'Igual a {name}'
export const WAIT_UNTIL = 'Até {time}'
export const WAIT_NO_DEADLINE = 'Sem prazo'
export const LOAD_FAILED = 'Não deu para ler as automações.'

// --- 1.4 Delete with a confirmation ---
export const DELETE_TITLE = 'Apagar'
export const DELETE_BOT_BODY = 'Apagar {name} e o histórico de runs.'
export const DELETE_PROJECT_BODY = 'Apagar {name} e o histórico de runs. As conversas abertas por runs anteriores não são apagadas.'
export const DELETE_DONT_ASK = 'Não perguntar de novo'
export const DELETE_SKIP_NOTICE = 'Esta confirmação não vai mais aparecer. Dá para mudar em Preferências.'
export const DELETE_FAILED = 'Não deu para apagar {name}'
export const PREFS_ASK_DELETE_AUTOMATION = 'Perguntar antes de apagar uma automação'
export const PREFS_ASK_DELETE_AUTOMATION_HELP = 'O histórico de runs também é apagado.'

// --- 1.5 Failures of a run ---
export const RUN_FAILURE_FALLBACK = 'O run falhou.'
