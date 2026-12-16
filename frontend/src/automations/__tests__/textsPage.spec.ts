import { describe, expect, it } from 'vitest'
import * as texts from '../textsPage'

// Each constant against the literal of the plan (TX 4), so a text never changes by accident.
const LITERALS: Record<string, string> = {
  NAV_AUTOMATIONS: 'Automações',
  PAGE_TITLE: 'Automações',
  PAGE_NEW: 'Nova automação',
  PAGE_SEARCH: 'Buscar…',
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
  COL_NAME: 'Nome',
  COL_PROJECT: 'Projeto',
  COL_NEXT_RUN: 'Próximo run',
  COL_LAST_RUN: 'Último run',
  LAST_RUN_DONE: 'Concluído {relative}',
  LAST_RUN_FAILED: 'Falhou {relative}',
  EMPTY_SEARCH: 'Nenhuma automação bate com a busca',
  EMPTY_FILTERS: 'Nenhuma automação bate com os filtros',
  EMPTY_NONE: 'Nenhuma automação ainda. Peça a um bot no chat, ou crie uma aqui.',
  DETAIL_LAST_RUN_FAILED: 'O último run falhou.',
  DETAIL_LAST_RUN: 'Último run',
  DETAIL_NOT_RUN_YET: 'Ainda não rodou',
  DETAIL_NEXT_RUN: 'Próximo run',
  DETAIL_RECENT_RUNS: 'Runs recentes',
  DETAIL_ALL_RUNS: 'Todos os {count} runs',
  DETAIL_ONE_RUN: 'Ver o run',
  DETAIL_PROMPT: 'Prompt',
  DETAIL_SHOW_MORE: 'Mostrar mais',
  DETAIL_SHOW_LESS: 'Mostrar menos',
  DETAIL_COPY_PROMPT: 'Copiar prompt',
  DETAIL_COPIED: 'Copiado',
  DETAIL_COPY_FAILED: 'Não deu para copiar',
  DETAIL_SCHEDULE: 'Agenda',
  DETAIL_REPEATS: 'Repete',
  DETAIL_GRACE: 'Tolerância',
  DETAIL_GRACE_NONE: 'Sem tolerância',
  DETAIL_GRACE_MINUTES: '{count} minutos',
  DETAIL_GRACE_HOURS: '{count} horas',
  DETAIL_GRACE_HOUR: '1 hora',
  DETAIL_PRECHECK: 'Precheck',
  DETAIL_PRECHECK_ON: 'Ligado, {timeout}',
  DETAIL_PRECHECK_NONE: 'Nenhum',
  DETAIL_EXECUTION: 'Execução',
  DETAIL_AGENT: 'Agente',
  DETAIL_TARGET_PROJECT: 'Projeto',
  DETAIL_TARGET_BOT: 'Bot',
  DETAIL_SESSION: 'Sessão',
  DETAIL_SESSION_REUSE: 'Reaproveita a sessão viva',
  DETAIL_SESSION_FRESH: 'Nova a cada run',
  DETAIL_EDIT: 'Editar',
  DETAIL_ACTIONS: 'Ações da automação',
  DETAIL_DELETE: 'Apagar automação',
  DETAIL_STARTING: 'Iniciando…',
  DETAIL_NOT_FOUND: 'Esta automação não existe mais',
  DETAIL_GO_BACK: 'Ir para Automações',
  DETAIL_AGENT_DEFAULT: 'Padrão das Preferências',
}

describe('textos da página de automações', () => {
  it('cada constante vale o literal do plano', () => {
    for (const [name, literal] of Object.entries(LITERALS)) expect((texts as Record<string, unknown>)[name], name).toBe(literal)
  })

  it('não há constante fora do plano', () => {
    expect(Object.keys(texts).sort()).toEqual(Object.keys(LITERALS).sort())
  })
})
