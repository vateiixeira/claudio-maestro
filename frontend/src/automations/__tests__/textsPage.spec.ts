import { describe, expect, it } from 'vitest'
import * as texts from '../textsPage'

// Each constant against the literal of the plan (TX 4), so a text never changes by accident.
const LITERALS: Record<string, string> = {
  NAV_AUTOMATIONS: 'Automações',
  PAGE_TITLE: 'Automações',
  PAGE_NEW: 'Nova automação',
  PAGE_SEARCH_TOO_LONG: 'Busca longa demais: a lista está sem filtro',
  FILTER_STATE: 'Estado',
  FILTER_ENABLED: 'Ativas',
  FILTER_PAUSED: 'Pausadas',
  FILTER_LAST_FAILED: 'Falhou',
  FILTER_LAST_SUCCEEDED: 'Deu certo',
  FILTER_NEVER_RAN: 'Nunca rodou',
  FILTER_BOT: 'Bot: {name}',
  FILTER_CLEAR: 'Limpar filtros',
  GROUP_NEEDS_ATTENTION: 'Precisa de atenção',
  GROUP_ACTIVE: 'Ativas',
  GROUP_PAUSED: 'Pausadas',
  COL_NAME: 'Automação',
  COL_PROJECT: 'De quem é',
  COL_NEXT_RUN: 'Próxima execução',
  COL_LAST_RUN: 'Última execução',
  LAST_RUN_DONE: 'Deu certo {relative}',
  LAST_RUN_FAILED: 'Falhou {relative}',
  EMPTY_SEARCH: 'Nenhuma automação combina com a busca. Tente outro nome ou limpe os filtros.',
  EMPTY_FILTERS: 'Nenhuma automação combina com os filtros. Limpe os filtros para ver todas.',
  EMPTY_NONE: 'Nenhuma automação ainda. Peça a um bot no chat, ou crie uma aqui.',
  DETAIL_LAST_RUN_FAILED: 'A última execução falhou.',
  DETAIL_LAST_RUN: 'Última execução',
  DETAIL_NOT_RUN_YET: 'Ainda não rodou',
  DETAIL_NEXT_RUN: 'Próxima execução',
  DETAIL_RECENT_RUNS: 'Execuções recentes',
  DETAIL_ALL_RUNS: 'Todas as {count} execuções',
  DETAIL_ONE_RUN: 'Ver a execução',
  DETAIL_PROMPT: 'Instruções',
  DETAIL_SHOW_MORE: 'Mostrar mais',
  DETAIL_SHOW_LESS: 'Mostrar menos',
  DETAIL_COPY_PROMPT: 'Copiar instruções',
  DETAIL_COPIED: 'Copiado',
  DETAIL_COPY_FAILED: 'Não deu para copiar',
  DETAIL_SCHEDULE: 'Agenda',
  DETAIL_REPEATS: 'Repete',
  DETAIL_GRACE: 'Tolerância',
  DETAIL_GRACE_NONE: 'Sem tolerância',
  DETAIL_GRACE_MINUTES: '{count} minutos',
  DETAIL_GRACE_HOURS: '{count} horas',
  DETAIL_GRACE_HOUR: '1 hora',
  DETAIL_PRECHECK: 'Comando de checagem',
  DETAIL_PRECHECK_ON: 'Ligado, {timeout}',
  DETAIL_PRECHECK_NONE: 'Nenhum',
  DETAIL_EXECUTION: 'Como roda',
  DETAIL_AGENT: 'Agente',
  DETAIL_TARGET_PROJECT: 'Projeto',
  DETAIL_TARGET_BOT: 'Bot',
  DETAIL_SESSION: 'Conversa',
  DETAIL_SESSION_REUSE: 'Continua a última conversa aberta',
  DETAIL_SESSION_FRESH: 'Nova a cada execução',
  DETAIL_EDIT: 'Editar',
  DETAIL_ACTIONS: 'Ações da automação',
  DETAIL_DELETE: 'Apagar automação',
  DETAIL_STARTING: 'Iniciando…',
  DETAIL_NOT_FOUND: 'Esta automação não existe mais',
  DETAIL_GO_BACK: 'Ir para Automações',
  DETAIL_AGENT_DEFAULT: 'Padrão das Preferências',
  PAGE_LEAD_ACTIVE: '{count} ativas',
  PAGE_LEAD_ACTIVE_ONE: '1 ativa',
  PAGE_LEAD_PAUSED: '{count} pausadas',
  PAGE_LEAD_PAUSED_ONE: '1 pausada',
  PAGE_LEAD_NEXT: 'A próxima é {name}, {time}.',
  PAGE_LEAD_FAILED: '{count} falharam na última execução.',
  PAGE_LEAD_FAILED_ONE: '{name} falhou na última execução.',
}

describe('textos da página de automações', () => {
  it('cada constante vale o literal do plano', () => {
    for (const [name, literal] of Object.entries(LITERALS)) expect((texts as Record<string, unknown>)[name], name).toBe(literal)
  })

  it('não há constante fora do plano', () => {
    expect(Object.keys(texts).sort()).toEqual(Object.keys(LITERALS).sort())
  })
})
