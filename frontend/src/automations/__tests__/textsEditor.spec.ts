import { describe, expect, it } from 'vitest'
import * as texts from '../textsEditor'

// Each constant against the literal of the plan (TX 6), so a text never changes by accident.
const LITERALS: Record<string, string | string[]> = {
  EDITOR_CREATE: 'Criar automação',
  EDITOR_EDIT: 'Editar automação',
  EDITOR_NAME: 'Nome da automação',
  EDITOR_NAME_PLACEHOLDER: 'Revisão do repositório nos dias úteis',
  EDITOR_PROMPT_BOT: 'O que ela deve fazer?',
  EDITOR_PROMPT_PROJECT: 'Prompt',
  EDITOR_PROMPT_PLACEHOLDER: 'Rode a auditoria semanal de dependências e resuma as mudanças arriscadas.',
  EDITOR_TARGET: 'Bot ou projeto',
  EDITOR_TARGET_PLACEHOLDER: 'Escolha um bot ou projeto',
  EDITOR_TARGET_SEARCH: 'Buscar bots e projetos…',
  EDITOR_TARGET_EMPTY: 'Nenhum bot ou projeto bate com a busca.',
  EDITOR_WHEN: 'Quando',
  EDITOR_CADENCE: 'Cadência',
  CADENCE_HOURLY: 'De hora em hora',
  CADENCE_DAILY: 'Diária',
  CADENCE_WEEKDAYS: 'Dias úteis',
  CADENCE_WEEKLY: 'Semanal',
  CADENCE_CRON: 'Cron personalizado',
  CADENCE_CUSTOM: 'Agenda personalizada',
  CADENCE_ONLY_EVENTS: 'Só em eventos',
  CADENCE_ON_EVENTS: 'Quando algo acontecer…',
  EDITOR_ON_EVENTS_DRAFT: 'Configure uma automação que rode quando ',
  EDITOR_ADD_EVENTS_DRAFT: 'Mude a automação “{name}” para que também rode quando ',
  EDITOR_MINUTE: 'Minuto',
  EDITOR_TIME: 'Horário',
  EDITOR_DAY: 'Dia',
  WEEKDAYS: ['Domingo', 'Segunda', 'Terça', 'Quarta', 'Quinta', 'Sexta', 'Sábado'],
  CRON_LABEL: 'Expressão cron',
  CRON_ENTER: 'Digite um cron de cinco campos.',
  CRON_INVALID: 'Digite um cron válido de cinco campos antes de salvar.',
  CRON_VALID: 'Cron válido',
  CRON_FIELDS: ['Minuto', 'Hora', 'Dia', 'Mês', 'Dia da semana'],
  EDITOR_EVENTS: 'Eventos',
  EDITOR_EVENTS_EDIT_DRAFT: 'Mude a automação “{name}”: ',
  EDITOR_RUNS_IN: 'Roda em',
  EDITOR_RESULTS_TO: 'Enviar resultados para',
  EDITOR_LET_REACT: 'Deixar {name} reagir',
  EDITOR_LET_REACT_HELP: 'Cada resultado abre um turno para {name} agir sobre ele.',
  EDITOR_AGENT: 'Agente',
  EDITOR_AGENT_IN_CHAT: 'O agente deste chat',
  EDITOR_AGENT_IN_CHAT_HELP: 'Um run num chat continua no agente desse chat.',
  EDITOR_MODEL: 'Modelo',
  EDITOR_EFFORT: 'Raciocínio',
  EDITOR_WORKSPACE: 'Pasta',
  EDITOR_SESSION: 'Sessão',
  EDITOR_SESSION_REUSE: 'Reaproveitar',
  EDITOR_SESSION_FRESH: 'Nova',
  EDITOR_SESSION_HELP: 'Reaproveitar manda os próximos runs para a última sessão viva da automação. Se ela não existir mais, o Maestro abre uma nova.',
  EDITOR_GRACE: 'Tolerância',
  GRACE_OPTIONS: ['Sem tolerância', '30 minutos', '1 hora', '3 horas', '12 horas', '24 horas', '48 horas'],
  EDITOR_GRACE_HELP: 'Se o Maestro estava fora no horário agendado, ele roda uma ocorrência perdida quando voltar dentro desta janela. Ocorrências mais antigas são puladas.',
  EDITOR_PRECHECK: 'Precheck',
  EDITOR_PRECHECK_TIMEOUT: 'Prazo',
  PRECHECK_TIMEOUTS: ['30 s', '1 min', '2 min', '5 min', '10 min'],
  EDITOR_PRECHECK_PLACEHOLDER: "gh pr list --json number -q '.[0].number'",
  EDITOR_FOOTER: 'Depois de salva, roda sozinha até ser pausada.',
  EDITOR_SAVE_CREATE: 'Criar',
  EDITOR_SAVING: 'Salvando…',
  EDITOR_SAVE_EDIT: 'Salvar alterações',
  EDITOR_SAVED: 'Automação salva.',
  EDITOR_UPDATED: 'Automação alterada.',
  EDITOR_SAVE_FAILED: 'Não deu para salvar a automação.',
  EDITOR_PROMPT_MISSING: 'Diga o que ela deve fazer.',
  EDITOR_NAME_MISSING: 'Dê um nome à automação.',
}

describe('textsEditor', () => {
  it('cada constante tem o literal do plano', () => {
    for (const [name, literal] of Object.entries(LITERALS)) expect(texts[name as keyof typeof texts], name).toEqual(literal)
  })

  it('não há constante fora do plano', () => {
    expect(Object.keys(texts).sort()).toEqual(Object.keys(LITERALS).sort())
  })
})
